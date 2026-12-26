"""history.clear removes visible messages and returns BUSY while a run is active."""

from __future__ import annotations

from testing.fakes.harness_fake import FakeHarness

from control_store.api import ControlStore, ControlStoreBusy
from harness.api import HarnessUnavailable
from session_manager.api import CANCEL_NOTICE, RECOVERY_NOTICE, SessionManager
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


class _DeleteFailHarness(FakeHarness):
    def delete_session(self, session_id: str) -> None:
        del session_id
        raise HarnessUnavailable("disk cleanup failed")


def test_history_clear_propagates_delete_failure(store: ControlStore) -> None:
    harness = _DeleteFailHarness("reply")
    manager = SessionManager(store, harness)
    manager.start()
    try:
        manager.send("sess-1", "op-clear-fail", "hello")
        assert manager.wait_until_idle()
        try:
            manager.clear_history("sess-1", "op-clear-fail-clear")
        except HarnessUnavailable as exc:
            assert exc.code == "UNAVAILABLE"
        else:
            raise AssertionError("expected delete failure to propagate")
        assert manager.list_messages("sess-1") != ()
    finally:
        manager.close()


def test_history_clear_replay_does_not_delete_new_session(store: ControlStore) -> None:
    manager, harness, _events = start_manager(store, "reply")
    try:
        manager.send("sess-1", "op-before-clear", "hello")
        assert manager.wait_until_idle()
        first = manager.clear_history("sess-1", "op-clear-once")
        assert first.cleared is True
        binding = store.get_harness_binding("sess-1")
        assert binding is not None and binding.binding_id
        new_binding = binding.binding_id
        replay = manager.clear_history("sess-1", "op-clear-once")
        assert replay.cleared is True
        again = store.get_harness_binding("sess-1")
        assert again is not None
        assert again.binding_id == new_binding
        harness.resume_session("sess-1", new_binding)
    finally:
        manager.close()


def test_history_clear_drops_cancel_and_recovery_notices(store: ControlStore) -> None:
    manager, harness, _events = start_manager(store, "stall")
    try:
        manager.send("sess-1", "op-cancel-clear", "first")
        manager.stop("sess-1")
        assert manager.wait_until_idle()
        manager.clear_history("sess-1", "op-clear-notices")
        harness.script = "reply"
        manager.send("sess-1", "op-after-clear", "second")
        assert manager.wait_until_idle()
        prompt = harness.prompts[-1]
        assert CANCEL_NOTICE not in prompt
        assert RECOVERY_NOTICE not in prompt
        assert prompt == "second"
    finally:
        manager.close()
