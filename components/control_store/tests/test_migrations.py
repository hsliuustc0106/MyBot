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


def test_v2_database_migrates_to_v3_without_data_loss(tmp_path: Path) -> None:
    path = tmp_path / "control.sqlite"
    apply_migrations_for_test(path, 2)
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "INSERT INTO sessions (id, clear_phase, created_at) VALUES (?, 0, ?)",
            ("sess-v2", "2026-12-27T00:00:00+00:00"),
        )
        conn.execute(
            """
            INSERT INTO approvals (
                invocation_id, session_id, tool, arguments, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "inv-v2",
                "sess-v2",
                "todo_delete",
                '{"id":"keep"}',
                "pending_approval",
                "2026-12-27T00:00:00+00:00",
                "2026-12-27T00:00:00+00:00",
            ),
        )
        conn.commit()
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()
    assert version == 2
    migrated = ControlStore(path)
    try:
        assert migrated.user_version() == schema_version()
        row = migrated.get_approval("inv-v2")
        assert row is not None
        assert row.session_id == "sess-v2"
        assert row.tool == "todo_delete"
        assert row.arguments == '{"id":"keep"}'
        assert row.status == "pending_approval"
        failed = migrated.mark_approval_terminal(
            "inv-v2",
            "failed",
            result_text="todo not found: missing-id",
        )
        assert failed.status == "failed"
        assert failed.result_text == "todo not found: missing-id"
    finally:
        migrated.close()


def test_v2_database_migrates_to_v4_without_data_loss(tmp_path: Path) -> None:
    path = tmp_path / "control.sqlite"
    apply_migrations_for_test(path, 2)
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "INSERT INTO sessions (id, clear_phase, created_at) VALUES (?, 0, ?)",
            ("sess-v2-keep", "2026-12-27T00:00:00+00:00"),
        )
        conn.execute(
            """
            INSERT INTO operations (
                id, session_id, kind, payload_text, status, run_id,
                user_message_id, assistant_message_id, error_code, error_message, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "op-v2-keep",
                "sess-v2-keep",
                "message.send",
                '{"text":"keep-v2"}',
                "completed",
                "run-v2-keep",
                "msg-user-v2",
                "msg-asst-v2",
                None,
                None,
                "2026-12-27T00:00:01+00:00",
            ),
        )
        conn.commit()
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()
    assert version == 2
    migrated = ControlStore(path)
    try:
        assert migrated.user_version() == schema_version()
        session = migrated.get_session("sess-v2-keep")
        assert session is not None
        assert session.session_id == "sess-v2-keep"
        assert session.title == "default"
        assert session.updated_at == "2026-12-27T00:00:00+00:00"
        assert session.deleted is False
        operation = migrated.reconcile_operation("op-v2-keep")
        assert operation is not None
        assert operation.id == "op-v2-keep"
        assert operation.session_id == "sess-v2-keep"
        assert operation.kind == "message.send"
        assert operation.payload_text == '{"text":"keep-v2"}'
        assert operation.status == "completed"
        assert operation.run_id == "run-v2-keep"
        assert operation.user_message_id == "msg-user-v2"
        assert operation.assistant_message_id == "msg-asst-v2"
        assert migrated.list_queue("sess-v2-keep") == ()
    finally:
        migrated.close()


def test_v3_database_migrates_to_v4_without_data_loss(tmp_path: Path) -> None:
    path = tmp_path / "control.sqlite"
    apply_migrations_for_test(path, 3)
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "INSERT INTO sessions (id, clear_phase, created_at) VALUES (?, 0, ?)",
            ("sess-v3", "2026-12-27T00:00:00+00:00"),
        )
        conn.execute(
            """
            INSERT INTO operations (
                id, session_id, kind, payload_text, status, run_id,
                user_message_id, assistant_message_id, error_code, error_message, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "op-v3",
                "sess-v3",
                "message.send",
                '{"text":"keep-me"}',
                "completed",
                "run-v3",
                "msg-user-v3",
                "msg-asst-v3",
                None,
                None,
                "2026-12-27T00:00:01+00:00",
            ),
        )
        conn.commit()
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()
    assert version == 3
    migrated = ControlStore(path)
    try:
        assert migrated.user_version() == schema_version()
        session = migrated.get_session("sess-v3")
        assert session is not None
        assert session.session_id == "sess-v3"
        assert session.title == "default"
        assert session.updated_at == "2026-12-27T00:00:00+00:00"
        assert session.deleted is False
        operation = migrated.reconcile_operation("op-v3")
        assert operation is not None
        assert operation.id == "op-v3"
        assert operation.session_id == "sess-v3"
        assert operation.kind == "message.send"
        assert operation.payload_text == '{"text":"keep-me"}'
        assert operation.status == "completed"
        assert operation.run_id == "run-v3"
        assert operation.user_message_id == "msg-user-v3"
        assert operation.assistant_message_id == "msg-asst-v3"
        assert migrated.list_queue("sess-v3") == ()
    finally:
        migrated.close()


def test_v4_database_migrates_unstarted_prefix_to_column(tmp_path: Path) -> None:
    path = tmp_path / "control.sqlite"
    apply_migrations_for_test(path, 4)
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "INSERT INTO sessions (id, clear_phase, created_at) VALUES (?, 0, ?)",
            ("sess-v4", "2026-12-27T00:00:00+00:00"),
        )
        conn.execute(
            """
            INSERT INTO messages (
                id, session_id, run_id, role, status, text,
                error_code, error_message, visible, created_at
            ) VALUES (?, ?, ?, 'assistant', 'failed', NULL, ?, ?, 1, ?)
            """,
            (
                "msg-a-op-v4",
                "sess-v4",
                "run-v4",
                "INTERNAL",
                "unstarted:internal error",
                "2026-12-27T00:00:01+00:00",
            ),
        )
        conn.commit()
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()
    assert version == 4
    migrated = ControlStore(path)
    try:
        assert migrated.user_version() == schema_version()
        messages = migrated.list_visible_messages("sess-v4")
        assert len(messages) == 1
        assert messages[0].unstarted is True
        assert messages[0].error_message == "internal error"
    finally:
        migrated.close()
    conn = sqlite3.connect(path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "UPDATE messages SET unstarted = 2 WHERE id = ?",
                ("msg-a-op-v4",),
            )
            conn.commit()
    finally:
        conn.close()
