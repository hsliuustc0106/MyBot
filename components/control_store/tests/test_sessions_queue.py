"""Session metadata, queue persistence, delete, and v4 migration."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from control_store.api import (
    ControlStore,
    ControlStoreBusy,
    ControlStoreConflict,
    ControlStoreNotFound,
    TerminalOutcome,
    apply_migrations_for_test,
    schema_version,
)


def test_fresh_store_lists_default_session_after_ensure(store: ControlStore) -> None:
    created = store.ensure_session("sess-1")
    assert created.title == "default"
    listed = store.list_sessions()
    assert [item.session_id for item in listed] == ["sess-1"]
    assert store.user_version() == schema_version()


def test_create_rename_delete_and_replay(store: ControlStore) -> None:
    store.ensure_session("sess-1")
    created = store.create_session("op-create", "笔记")
    assert created.session_id == "sess-2"
    assert created.title == "笔记"
    replay = store.create_session("op-create", "笔记")
    assert replay.replayed is True
    assert replay.session_id == created.session_id
    with pytest.raises(ControlStoreConflict):
        store.create_session("op-create", "另一标题")
    renamed = store.rename_session(created.session_id, "日记", "op-rename")
    assert renamed.title == "日记"
    store.delete_session(created.session_id, "op-delete")
    assert store.session_is_live(created.session_id) is False
    replay_delete = store.delete_session(created.session_id, "op-delete")
    assert replay_delete.replayed is True
    with pytest.raises(ControlStoreNotFound):
        store.rename_session(created.session_id, "再次", "op-rename-2")


def test_queue_edit_cancel_and_promote(store: ControlStore) -> None:
    store.ensure_session("sess-1")
    store.accept_send("sess-1", "op-run", "first")
    queued = store.enqueue_send("sess-1", "op-queued", "second")
    assert queued.position == 1
    items = store.list_queue("sess-1")
    assert items[0].text == "second"
    edited = store.edit_queue_item("sess-1", queued.queue_id, "second-edited", "op-edit")
    assert edited.text == "second-edited"
    extra = store.enqueue_send("sess-1", "op-queued-2", "third")
    store.cancel_queue_item("sess-1", extra.queue_id, "op-cancel")
    remaining = store.list_queue("sess-1")
    assert [item.text for item in remaining] == ["second-edited"]
    store.commit_terminal(
        "run-op-run",
        TerminalOutcome(status="completed", text="done"),
    )
    head = store.pop_queue_head("sess-1")
    assert head is not None
    started = store.start_queued_send("sess-1", head.operation_id, head.text)
    assert started.run_id == "run-op-queued"
    messages = store.list_visible_messages("sess-1")
    assert messages[-1].text == "second-edited"


def test_delete_busy_and_clears_queue(store: ControlStore) -> None:
    store.ensure_session("sess-1")
    created = store.create_session("op-busy-create", "并行")
    store.accept_send(created.session_id, "op-busy-run", "hello")
    with pytest.raises(ControlStoreBusy):
        store.delete_session(created.session_id, "op-busy-delete")
    store.request_stop(created.session_id)
    store.commit_terminal(
        "run-op-busy-run",
        TerminalOutcome(status="cancelled"),
    )
    store.accept_send(created.session_id, "op-hold", "hold")
    queued = store.enqueue_send(created.session_id, "op-hold-q", "later")
    assert queued.queue_id
    store.request_stop(created.session_id)
    store.commit_terminal(
        "run-op-hold",
        TerminalOutcome(status="cancelled"),
    )
    store.delete_session(created.session_id, "op-delete-queued")
    assert store.list_queue(created.session_id) == ()


def test_v2_database_migrates_to_v4(tmp_path: Path) -> None:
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
    finally:
        conn.close()
    store = ControlStore(path)
    try:
        assert store.user_version() == schema_version()
        kept_session = store.get_session("sess-v2-keep")
        assert kept_session is not None
        assert kept_session.session_id == "sess-v2-keep"
        kept_operation = store.reconcile_operation("op-v2-keep")
        assert kept_operation is not None
        assert kept_operation.payload_text == '{"text":"keep-v2"}'
        assert kept_operation.status == "completed"
        store.ensure_session("sess-1")
        created = store.create_session("op-migrate-v2", "迁移")
        assert created.title == "迁移"
        store.insert_approval("inv-v2-chain", "sess-1", "todo_delete", '{"id":"keep"}')
        failed = store.mark_approval_terminal(
            "inv-v2-chain",
            "failed",
            result_text="todo not found: missing-id",
        )
        assert failed.status == "failed"
    finally:
        store.close()


def test_v3_database_migrates_to_v4(tmp_path: Path) -> None:
    path = tmp_path / "control.sqlite"
    apply_migrations_for_test(path, 3)
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "INSERT INTO sessions (id, clear_phase, created_at) VALUES (?, 0, ?)",
            ("sess-v3-keep", "2026-12-27T00:00:00+00:00"),
        )
        conn.execute(
            """
            INSERT INTO operations (
                id, session_id, kind, payload_text, status, run_id,
                user_message_id, assistant_message_id, error_code, error_message, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "op-v3-keep",
                "sess-v3-keep",
                "message.send",
                '{"text":"keep-v3"}',
                "completed",
                "run-v3-keep",
                "msg-user-v3",
                "msg-asst-v3",
                None,
                None,
                "2026-12-27T00:00:01+00:00",
            ),
        )
        conn.commit()
    finally:
        conn.close()
    store = ControlStore(path)
    try:
        assert store.user_version() == schema_version()
        kept_session = store.get_session("sess-v3-keep")
        assert kept_session is not None
        assert kept_session.session_id == "sess-v3-keep"
        kept_operation = store.reconcile_operation("op-v3-keep")
        assert kept_operation is not None
        assert kept_operation.payload_text == '{"text":"keep-v3"}'
        assert kept_operation.status == "completed"
        store.ensure_session("sess-1")
        created = store.create_session("op-migrate-v3", "迁移")
        assert created.title == "迁移"
        store.insert_approval("inv-v3-chain", "sess-1", "todo_delete", '{"id":"keep"}')
        failed = store.mark_approval_terminal(
            "inv-v3-chain",
            "failed",
            result_text="todo not found: missing-id",
        )
        assert failed.status == "failed"
        assert store.list_queue("sess-1") == ()
    finally:
        store.close()
