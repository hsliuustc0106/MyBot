"""Session metadata, queue persistence, delete, and v3 migration."""

from __future__ import annotations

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


def test_v2_database_migrates_to_v3(tmp_path: Path) -> None:
    path = tmp_path / "control.sqlite"
    apply_migrations_for_test(path, 2)
    store = ControlStore(path)
    try:
        assert store.user_version() == 3
        store.ensure_session("sess-1")
        created = store.create_session("op-migrate", "迁移")
        assert created.title == "迁移"
    finally:
        store.close()
