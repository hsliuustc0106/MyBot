"""DSH_HOME permissions and flock-protected deletion."""

from __future__ import annotations

import fcntl
import os
from pathlib import Path

import pytest

from harness.api import HarnessNotFound, HarnessSessionOwned
from provider_dsh.home import (
    delete_closed_session,
    find_session_dir,
    list_session_binding_ids,
    prepare_dsh_home,
)


def test_prepare_dsh_home_sets_0700(tmp_path: Path) -> None:
    home = prepare_dsh_home(tmp_path / "dsh-home")
    assert (home.stat().st_mode & 0o777) == 0o700


def test_delete_holds_exclusive_nonblocking_flock(tmp_path: Path) -> None:
    home = prepare_dsh_home(tmp_path / "dsh-home")
    session_dir = home / "sessions" / "proj" / "bind-1"
    session_dir.mkdir(parents=True)
    lock_path = session_dir / "session.lock"
    lock_path.write_text("", encoding="utf-8")
    fd = os.open(lock_path, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(HarnessSessionOwned) as raised:
            delete_closed_session(home, "bind-1")
        assert raised.value.code == "SESSION_ALREADY_OWNED"
        assert session_dir.is_dir()
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
    delete_closed_session(home, "bind-1")
    assert not session_dir.exists()


def test_list_session_binding_ids_skips_symlink_directories(tmp_path: Path) -> None:
    home = prepare_dsh_home(tmp_path / "dsh-home")
    project = home / "sessions" / "proj"
    project.mkdir(parents=True)
    real = project / "bind-1"
    real.mkdir()
    target = tmp_path / "outside"
    target.mkdir()
    (target / "keep.txt").write_text("keep", encoding="utf-8")
    (project / "linked-session").symlink_to(target, target_is_directory=True)
    listed = list_session_binding_ids(home)
    assert listed == ["bind-1"]
    assert (project / "linked-session").is_symlink()
    assert (target / "keep.txt").read_text(encoding="utf-8") == "keep"


def test_symlink_project_directory_is_not_scanned_or_deleted(tmp_path: Path) -> None:
    home = prepare_dsh_home(tmp_path / "dsh-home")
    sessions = home / "sessions"
    sessions.mkdir(parents=True)
    outside = tmp_path / "outside-proj"
    session_dir = outside / "sess-a"
    session_dir.mkdir(parents=True)
    (session_dir / "keep.txt").write_text("keep", encoding="utf-8")
    link = sessions / "linked-proj"
    link.symlink_to(outside, target_is_directory=True)
    assert list_session_binding_ids(home) == []
    assert find_session_dir(home, "sess-a") is None
    with pytest.raises(HarnessNotFound):
        delete_closed_session(home, "sess-a")
    assert link.is_symlink()
    assert session_dir.is_dir()
    assert (session_dir / "keep.txt").read_text(encoding="utf-8") == "keep"


def test_symlink_sessions_root_is_not_scanned_or_deleted(tmp_path: Path) -> None:
    home = prepare_dsh_home(tmp_path / "dsh-home")
    outside = tmp_path / "outside-sessions"
    session_dir = outside / "proj" / "sess-a"
    session_dir.mkdir(parents=True)
    (session_dir / "keep.txt").write_text("keep", encoding="utf-8")
    link = home / "sessions"
    link.symlink_to(outside, target_is_directory=True)
    assert list_session_binding_ids(home) == []
    assert find_session_dir(home, "sess-a") is None
    with pytest.raises(HarnessNotFound):
        delete_closed_session(home, "sess-a")
    assert link.is_symlink()
    assert session_dir.is_dir()
    assert (session_dir / "keep.txt").read_text(encoding="utf-8") == "keep"


def _prepare_closed_session(home: Path) -> Path:
    session_dir = home / "sessions" / "proj" / "bind-1"
    session_dir.mkdir(parents=True)
    return session_dir


def _assert_external_cache_kept(home: Path, session_dir: Path, external: Path) -> None:
    delete_closed_session(home, "bind-1")
    assert not session_dir.exists()
    assert external.is_file()
    assert external.read_text(encoding="utf-8") == "keep"


def test_delete_does_not_follow_storages_symlink(tmp_path: Path) -> None:
    home = prepare_dsh_home(tmp_path / "dsh-home")
    session_dir = _prepare_closed_session(home)
    outside = tmp_path / "outside-storages"
    external = outside / "session_projcache" / "sessions" / "bind-1.json"
    external.parent.mkdir(parents=True)
    external.write_text("keep", encoding="utf-8")
    (home / "storages").symlink_to(outside, target_is_directory=True)
    _assert_external_cache_kept(home, session_dir, external)
    assert (home / "storages").is_symlink()


def test_delete_does_not_follow_session_projcache_symlink(tmp_path: Path) -> None:
    home = prepare_dsh_home(tmp_path / "dsh-home")
    session_dir = _prepare_closed_session(home)
    storages = home / "storages"
    storages.mkdir()
    outside = tmp_path / "outside-projcache"
    external = outside / "sessions" / "bind-1.json"
    external.parent.mkdir(parents=True)
    external.write_text("keep", encoding="utf-8")
    (storages / "session_projcache").symlink_to(outside, target_is_directory=True)
    _assert_external_cache_kept(home, session_dir, external)
    assert (storages / "session_projcache").is_symlink()


def test_delete_does_not_follow_projcache_sessions_symlink(tmp_path: Path) -> None:
    home = prepare_dsh_home(tmp_path / "dsh-home")
    session_dir = _prepare_closed_session(home)
    projcache = home / "storages" / "session_projcache"
    projcache.mkdir(parents=True)
    outside = tmp_path / "outside-cache-sessions"
    outside.mkdir()
    external = outside / "bind-1.json"
    external.write_text("keep", encoding="utf-8")
    (projcache / "sessions").symlink_to(outside, target_is_directory=True)
    _assert_external_cache_kept(home, session_dir, external)
    assert (projcache / "sessions").is_symlink()


def test_delete_does_not_follow_cache_file_symlink(tmp_path: Path) -> None:
    home = prepare_dsh_home(tmp_path / "dsh-home")
    session_dir = _prepare_closed_session(home)
    cache_dir = home / "storages" / "session_projcache" / "sessions"
    cache_dir.mkdir(parents=True)
    external = tmp_path / "outside-bind-1.json"
    external.write_text("keep", encoding="utf-8")
    cache = cache_dir / "bind-1.json"
    cache.symlink_to(external)
    _assert_external_cache_kept(home, session_dir, external)
    assert cache.is_symlink()
