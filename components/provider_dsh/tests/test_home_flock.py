"""DSH_HOME permissions and flock-protected deletion."""

from __future__ import annotations

import fcntl
import os
from pathlib import Path

import pytest

from harness.api import HarnessSessionOwned
from provider_dsh.home import delete_closed_session, prepare_dsh_home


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
