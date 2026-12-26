"""T1 idempotency matrix: new, duplicate identical, duplicate conflicting."""

from __future__ import annotations

import pytest

from control_store.api import ControlStore, ControlStoreConflict


def test_accept_send_creates_operation_and_run(store: ControlStore) -> None:
    result = store.accept_send("sess-1", "op-1", "hello")
    assert result.replayed is False
    assert result.run_id == "run-op-1"
    assert result.user_message_id == "msg-u-op-1"
    messages = store.list_visible_messages("sess-1")
    assert len(messages) == 1
    assert messages[0].role == "user"
    assert messages[0].status == "delivered"
    assert messages[0].text == "hello"


def test_accept_send_replays_identical_payload(store: ControlStore) -> None:
    first = store.accept_send("sess-1", "op-1", "hello")
    second = store.accept_send("sess-1", "op-1", "hello")
    assert second.replayed is True
    assert second.run_id == first.run_id
    assert second.user_message_id == first.user_message_id
    assert len(store.list_visible_messages("sess-1")) == 1


def test_accept_send_conflict_on_different_text(store: ControlStore) -> None:
    store.accept_send("sess-1", "op-1", "hello")
    with pytest.raises(ControlStoreConflict) as exc:
        store.accept_send("sess-1", "op-1", "other")
    assert exc.value.code == "CONFLICT"


def test_accept_send_conflict_on_different_session(store: ControlStore) -> None:
    store.accept_send("sess-1", "op-1", "hello")
    with pytest.raises(ControlStoreConflict) as exc:
        store.accept_send("sess-2", "op-1", "hello")
    assert exc.value.code == "CONFLICT"
    assert store.list_visible_messages("sess-2") == ()
