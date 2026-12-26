"""Forward-only PRAGMA user_version migrations."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from control_store.api import ControlStore, apply_migrations_for_test, schema_version


def test_fresh_database_reaches_current_user_version(store: ControlStore) -> None:
    assert store.user_version() == schema_version()


def test_reopen_does_not_rewrite_schema(tmp_path: Path) -> None:
    path = tmp_path / "control.sqlite"
    first = ControlStore(path)
    first.accept_send("sess-1", "op-1", "hello")
    first.close()
    second = ControlStore(path)
    try:
        assert second.user_version() == schema_version()
        replay = second.accept_send("sess-1", "op-1", "hello")
        assert replay.replayed is True
    finally:
        second.close()


def test_migrations_refuse_to_go_backwards(tmp_path: Path) -> None:
    path = tmp_path / "control.sqlite"
    apply_migrations_for_test(path, 1)
    with pytest.raises(Exception) as exc:
        apply_migrations_for_test(path, 0)
    assert "forward-only" in str(exc.value)
    conn = sqlite3.connect(path)
    try:
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()
    assert version == 1
