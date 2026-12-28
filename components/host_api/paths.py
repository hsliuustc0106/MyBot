"""Controlled path resolution under data_dir notes and docs roots."""

from __future__ import annotations

import os
from pathlib import Path

MAX_FILE_BYTES = 1_048_576
MAX_RETURN_CHARS = 20_000
PROFILE_BUDGET_CHARS = 800
TRUNCATE_MARK = "[truncated]"
NOTE_SUFFIXES = frozenset({".md"})
DOC_SUFFIXES = frozenset({".md", ".txt", ".pdf"})


class PathDenied(ValueError):
    pass


def cap_text(text: str, limit: int = MAX_RETURN_CHARS) -> str:
    if len(text) <= limit:
        return text
    keep = max(0, limit - len(TRUNCATE_MARK))
    return text[:keep] + TRUNCATE_MARK


def ensure_dir(path: Path) -> Path:
    if path.exists() or path.is_symlink():
        if path.is_symlink() or not path.is_dir():
            raise PathDenied("controlled directory is not a real directory")
    else:
        path.mkdir(parents=True, exist_ok=True)
        if path.is_symlink() or not path.is_dir():
            raise PathDenied("controlled directory is not a real directory")
    return path.resolve()


def resolve_controlled(
    root: Path,
    relative: str,
    *,
    suffixes: frozenset[str],
    must_exist: bool,
) -> Path:
    if relative.strip() == "":
        raise PathDenied("empty path")
    raw = relative.replace("\\", "/")
    if raw.startswith("/") or raw.startswith("~") or raw.startswith("\\"):
        raise PathDenied("absolute path")
    parts = Path(raw).parts
    if not parts or any(part in {"..", ".", ""} for part in parts):
        raise PathDenied("path escape")
    if any(part.startswith(".") for part in parts):
        raise PathDenied("hidden path")
    resolved_root = ensure_dir(root)
    cursor = root
    for part in parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise PathDenied("symlink")
    candidate = root.joinpath(*parts)
    if must_exist:
        if not candidate.exists():
            raise PathDenied("missing")
        resolved = candidate.resolve()
    else:
        parent = candidate.parent
        if parent.exists():
            resolved_parent = parent.resolve()
            try:
                resolved_parent.relative_to(resolved_root)
            except ValueError as exc:
                raise PathDenied("outside root") from exc
        resolved = resolved_root.joinpath(*parts)
    try:
        resolved.relative_to(resolved_root)
    except ValueError as exc:
        raise PathDenied("outside root") from exc
    if resolved.suffix.lower() not in suffixes:
        raise PathDenied("suffix")
    if resolved.exists():
        if resolved.is_symlink() or not resolved.is_file():
            raise PathDenied("not a file")
        if resolved.stat().st_size > MAX_FILE_BYTES:
            raise PathDenied("too large")
    elif must_exist:
        raise PathDenied("missing")
    return resolved


def list_controlled(root: Path, *, suffixes: frozenset[str]) -> tuple[str, ...]:
    resolved_root = ensure_dir(root)
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(resolved_root, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = [
            name
            for name in dirnames
            if not name.startswith(".") and not (current / name).is_symlink()
        ]
        for name in filenames:
            if name.startswith("."):
                continue
            path = current / name
            if path.is_symlink() or not path.is_file():
                continue
            if path.suffix.lower() not in suffixes:
                continue
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            relative = path.resolve().relative_to(resolved_root).as_posix()
            found.append(relative)
    found.sort()
    return tuple(found)


def read_text_file(path: Path) -> str:
    data = path.read_bytes()
    if len(data) > MAX_FILE_BYTES:
        raise PathDenied("too large")
    return data.decode("utf-8")
