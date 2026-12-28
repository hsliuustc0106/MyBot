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


def _is_real_dir(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode)


def _contained_in_home(dsh_home: Path, path: Path) -> bool:
    try:
        home = dsh_home.resolve()
        resolved = path.resolve()
        resolved.relative_to(home)
    except (OSError, ValueError):
        return False
    current = path
    while True:
        if current.is_symlink():
            return False
        if current == dsh_home or current == current.parent:
            break
        current = current.parent
    return True


def _real_session_dir(dsh_home: Path, path: Path) -> bool:
    return _is_real_dir(path) and _contained_in_home(dsh_home, path)


def list_session_binding_ids(dsh_home: Path) -> list[str]:
    sessions_root = dsh_home / "sessions"
    if not _real_session_dir(dsh_home, sessions_root):
        return []
    found: list[str] = []
    for project in sessions_root.iterdir():
        if not _real_session_dir(dsh_home, project):
            continue
        for child in project.iterdir():
            if not _real_session_dir(dsh_home, child):
                continue
            try:
                found.append(decode_segment(child.name))
            except (HarnessInvalid, ValueError):
                continue
    return found


def find_session_dir(dsh_home: Path, binding_id: str) -> Path | None:
    sessions_root = dsh_home / "sessions"
    if not _real_session_dir(dsh_home, sessions_root):
        return None
    encoded = encode_segment(binding_id)
    for project in sessions_root.iterdir():
        if not _real_session_dir(dsh_home, project):
            continue
        candidate = project / encoded
        if not _real_session_dir(dsh_home, candidate):
            continue
        return candidate
    return None


def projection_cache_path(dsh_home: Path, binding_id: str) -> Path:
    encoded = encode_segment(binding_id)
    return dsh_home / "storages" / "session_projcache" / "sessions" / f"{encoded}.json"


def _safe_cache_file(dsh_home: Path, cache: Path) -> bool:
    try:
        info = cache.lstat()
    except OSError:
        return False
    if not stat.S_ISREG(info.st_mode):
        return False
    return _contained_in_home(dsh_home, cache)


def delete_closed_session(dsh_home: Path, binding_id: str) -> None:
    session_dir = find_session_dir(dsh_home, binding_id)
    if session_dir is None:
        raise HarnessNotFound()
    if not _real_session_dir(dsh_home, session_dir):
        raise HarnessInvalid("session path must stay inside dsh home")
    lock_path = session_dir / "session.lock"
    if lock_path.is_symlink():
        raise HarnessInvalid("session lock must not be a symlink")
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
        if _safe_cache_file(dsh_home, cache):
            cache.unlink()
    finally:
        os.close(fd)
