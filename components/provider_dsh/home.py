"""DSH_HOME ownership, session paths, and flock-protected deletion."""

from __future__ import annotations

import fcntl
import os
import shutil
import stat
from pathlib import Path

from harness.api import HarnessInvalid, HarnessNotFound, HarnessSessionOwned


def prepare_dsh_home(path: Path) -> Path:
    if path.exists() or path.is_symlink():
        _require_trusted_home(path)
    path.mkdir(parents=True, exist_ok=True)
    _require_trusted_home(path)
    os.chmod(path, stat.S_IRWXU)
    mode = path.stat().st_mode & 0o777
    if mode != 0o700:
        raise HarnessInvalid("dsh home permissions must be 0700")
    return path


def _require_trusted_home(path: Path) -> None:
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode):
        raise HarnessInvalid("dsh home must not be a symlink")
    if not stat.S_ISDIR(info.st_mode):
        raise HarnessInvalid("dsh home must be a directory")
    if info.st_uid != os.getuid():
        raise HarnessInvalid("dsh home owner must be the current user")


def encode_segment(raw: str) -> str:
    if raw == "":
        raise HarnessInvalid("empty session id")
    if raw == ".":
        return "~002E"
    if raw == "..":
        return "~002E~002E"
    out: list[str] = []
    for char in raw:
        if char != "~" and (char.isalnum() or char in "._-"):
            out.append(char)
        else:
            out.append(f"~{ord(char):04X}")
    return "".join(out)


def decode_segment(encoded: str) -> str:
    if encoded == "":
        raise HarnessInvalid("empty session id")
    out: list[str] = []
    index = 0
    while index < len(encoded):
        char = encoded[index]
        if char != "~":
            out.append(char)
            index += 1
            continue
        hexpart = encoded[index + 1 : index + 5]
        if len(hexpart) != 4:
            raise HarnessInvalid("invalid session id encoding")
        out.append(chr(int(hexpart, 16)))
        index += 5
    return "".join(out)


def list_session_binding_ids(dsh_home: Path) -> list[str]:
    sessions_root = dsh_home / "sessions"
    if not sessions_root.is_dir():
        return []
    found: list[str] = []
    for project in sessions_root.iterdir():
        if project.is_symlink() or not project.is_dir():
            continue
        for child in project.iterdir():
            if child.is_symlink() or not child.is_dir():
                continue
            try:
                found.append(decode_segment(child.name))
            except (HarnessInvalid, ValueError):
                continue
    return found


def find_session_dir(dsh_home: Path, binding_id: str) -> Path | None:
    sessions_root = dsh_home / "sessions"
    if not sessions_root.is_dir():
        return None
    encoded = encode_segment(binding_id)
    for project in sessions_root.iterdir():
        if project.is_symlink() or not project.is_dir():
            continue
        candidate = project / encoded
        if candidate.is_symlink() or not candidate.is_dir():
            continue
        return candidate
    return None


def projection_cache_path(dsh_home: Path, binding_id: str) -> Path:
    encoded = encode_segment(binding_id)
    return dsh_home / "storages" / "session_projcache" / "sessions" / f"{encoded}.json"


def delete_closed_session(dsh_home: Path, binding_id: str) -> None:
    session_dir = find_session_dir(dsh_home, binding_id)
    if session_dir is None:
        raise HarnessNotFound()
    if session_dir.is_symlink():
        raise HarnessInvalid("session path must not be a symlink")
    lock_path = session_dir / "session.lock"
    if not lock_path.exists():
        lock_path.touch()
    fd = os.open(lock_path, os.O_RDWR)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise HarnessSessionOwned() from exc
        cache = projection_cache_path(dsh_home, binding_id)
        shutil.rmtree(session_dir)
        if cache.is_file():
            cache.unlink()
    finally:
        os.close(fd)
