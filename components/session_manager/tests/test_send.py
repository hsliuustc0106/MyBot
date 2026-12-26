"""Send completes a turn and records visible history."""

from __future__ import annotations

from control_store.api import ControlStore, ControlStoreBusy, ControlStoreConflict
from session_manager.tests.conftest import start_manager


def test_send_streams_monotonic_seq_and_commits_completed(store: ControlStore) -> None:
    manager, _harness, events = start_manager(store, "reply", reply_text="abcd")
    try:
        accepted = manager.send("sess-1", "op-send", "hello")
        assert manager.wait_until_idle()
        deltas = [event for event in events if event.event == "message.delta"]
        assert [item.params["seq"] for item in deltas] == list(range(1, len(deltas) + 1))
        terminal = [event for event in events if event.event == "reply.terminal"][-1]
        assert terminal.params["status"] == "completed"
        messages = manager.list_messages("sess-1")
        assert messages[0].role == "user"
        assert messages[0].status == "delivered"
        assert messages[-1].status == "completed"
        assert messages[-1].text == "abcd"
        replay = manager.send("sess-1", "op-send", "hello")
        assert replay.replayed is True
        assert replay.run_id == accepted.run_id
        assert replay.user_message_id == accepted.user_message_id
    finally:
        manager.close()


def test_send_conflict_and_busy(store: ControlStore) -> None:
    manager, _harness, _events = start_manager(store, "stall")
    try:
        manager.send("sess-1", "op-busy-1", "hello")
        try:
            manager.send("sess-1", "op-busy-2", "again")
        except ControlStoreBusy as exc:
            assert exc.code == "BUSY"
        else:
            raise AssertionError("expected BUSY")
        manager.stop("sess-1")
        assert manager.wait_until_idle()
        manager.send("sess-1", "op-conflict", "hello")
        manager.stop("sess-1")
        assert manager.wait_until_idle()
        try:
            manager.send("sess-1", "op-conflict", "different")
        except ControlStoreConflict as exc:
            assert exc.code == "CONFLICT"
        else:
            raise AssertionError("expected CONFLICT")
    finally:
        manager.close()
