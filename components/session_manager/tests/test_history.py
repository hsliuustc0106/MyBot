"""history.clear removes visible messages and returns BUSY while a run is active."""

from __future__ import annotations

from control_store.api import ControlStore, ControlStoreBusy
from session_manager.tests.conftest import start_manager


def test_history_clear_removes_visible_messages(store: ControlStore) -> None:
    manager, _harness, _events = start_manager(store, "reply")
    try:
        manager.send("sess-1", "op-clear", "hello")
        assert manager.wait_until_idle()
        manager.clear_history("sess-1")
        assert manager.list_messages("sess-1") == ()
    finally:
        manager.close()


def test_history_clear_busy_during_active_run(store: ControlStore) -> None:
    manager, _harness, _events = start_manager(store, "stall")
    try:
        manager.send("sess-1", "op-clear-busy", "hello")
        try:
            manager.clear_history("sess-1")
        except ControlStoreBusy as exc:
            assert exc.code == "BUSY"
        else:
            raise AssertionError("expected BUSY")
        manager.stop("sess-1")
        assert manager.wait_until_idle()
    finally:
        manager.close()
