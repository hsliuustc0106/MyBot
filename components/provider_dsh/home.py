"""DSH_HOME ownership, session paths, and flock-protected deletion."""

from __future__ import annotations

import fcntl
import os
import shutil
import stat
from pathlib import Path

from harness.api import HarnessError, HarnessInvalid, HarnessNotFound


def prepare_dsh_home(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, stat.S_IRWXU)
    mode = path.stat().st_mode & 0o777
    if mode != 0o700:
        raise HarnessInvalid("dsh home permissions must be 0700")
    return path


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


def find_session_dir(dsh_home: Path, binding_id: str) -> Path | None:
    sessions_root = dsh_home / "sessions"
    if not sessions_root.is_dir():
        return None
    encoded = encode_segment(binding_id)
    for project in sessions_root.iterdir():
        candidate = project / encoded
        if candidate.is_dir():
            return candidate
    return None


def projection_cache_path(dsh_home: Path, binding_id: str) -> Path:
    encoded = encode_segment(binding_id)
    return dsh_home / "storages" / "session_projcache" / "sessions" / f"{encoded}.json"


def delete_closed_session(dsh_home: Path, binding_id: str) -> None:
    session_dir = find_session_dir(dsh_home, binding_id)
    if session_dir is None:
        raise HarnessNotFound()
    lock_path = session_dir / "session.lock"
    if not lock_path.exists():
        lock_path.touch()
    fd = os.open(lock_path, os.O_RDWR)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise HarnessError("SESSION_ALREADY_OWNED", "session already owned") from exc
        cache = projection_cache_path(dsh_home, binding_id)
        shutil.rmtree(session_dir)
        if cache.is_file():
            cache.unlink()
    finally:
        os.close(fd)
