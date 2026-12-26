"""Stop cancels the active turn and drops late harness chunks."""

from __future__ import annotations

from control_store.api import ControlStore
from session_manager.tests.conftest import start_manager


def test_stop_cancels_active_run_without_assistant_text(store: ControlStore) -> None:
    manager, _harness, events = start_manager(store, "stall")
    try:
        accepted = manager.send("sess-1", "op-stop", "hello")
        stopped = manager.stop("sess-1", accepted.run_id)
        assert stopped.status == "cancelled"
        assert stopped.run_id == accepted.run_id
        assert manager.wait_until_idle()
        terminal = [event for event in events if event.event == "reply.terminal"][-1]
        assert terminal.params["status"] == "cancelled"
        message = terminal.params["message"]
        assert isinstance(message, dict)
        assert "text" not in message
        idle = manager.stop("sess-1")
        assert idle.status == "idle"
        assert idle.run_id is None
    finally:
        manager.close()


def test_late_chunks_after_cancel_are_dropped(store: ControlStore) -> None:
    manager, _harness, events = start_manager(store, "late_chunks_after_cancel")
    try:
        manager.send("sess-1", "op-late", "hello")
        manager.stop("sess-1")
        assert manager.wait_until_idle()
        deltas = [event.params["delta"] for event in events if event.event == "message.delta"]
        assert "ible-late" not in deltas
        terminal = [event for event in events if event.event == "reply.terminal"][-1]
        assert terminal.params["status"] == "cancelled"
    finally:
        manager.close()
