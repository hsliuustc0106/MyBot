"""history.clear removes visible messages and returns BUSY while a run is active."""

from __future__ import annotations

from pathlib import Path

import pytest
from testing.fakes.harness_fake import FakeHarness

from control_store.api import ControlStore, ControlStoreBusy, HistoryClearResult
from harness.api import HarnessNotFound, HarnessUnavailable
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
    def delete_binding(self, binding_id: str) -> None:
        del binding_id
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
        assert manager.list_messages("sess-1") == ()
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


class _MissingOldCloseHarness(FakeHarness):
    def __init__(self) -> None:
        super().__init__("reply")
        self.missing_binding: str | None = None

    def close_binding(self, binding_id: str) -> None:
        if self.missing_binding is not None and binding_id == self.missing_binding:
            raise HarnessNotFound()
        super().close_binding(binding_id)


class _ClearBoomStore(ControlStore):
    def history_clear(
        self,
        session_id: str,
        operation_id: str | None = None,
    ) -> HistoryClearResult:
        del session_id, operation_id
        raise RuntimeError("clear boom")


class _SaveBoomStore(ControlStore):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.fail_next_save = False

    def save_harness_binding(
        self,
        session_id: str,
        binding_id: str,
        *,
        durable: bool = True,
    ) -> None:
        if self.fail_next_save:
            self.fail_next_save = False
            raise RuntimeError("save boom")
        super().save_harness_binding(session_id, binding_id, durable=durable)


def test_history_clear_missing_old_binding_still_succeeds(store: ControlStore) -> None:
    harness = _MissingOldCloseHarness()
    manager = SessionManager(store, harness)
    manager.start()
    try:
        manager.send("sess-1", "op-before-missing", "hello")
        assert manager.wait_until_idle()
        binding = store.get_harness_binding("sess-1")
        assert binding is not None and binding.binding_id
        harness.missing_binding = binding.binding_id
        first = manager.clear_history("sess-1", "op-clear-missing")
        assert first.cleared is True
        assert manager.list_messages("sess-1") == ()
        replay = manager.clear_history("sess-1", "op-clear-missing")
        assert replay.cleared is True
        new_binding = store.get_harness_binding("sess-1")
        assert new_binding is not None and new_binding.binding_id
        harness.resume_session("sess-1", new_binding.binding_id)
    finally:
        manager.close()


def test_history_clear_store_failure_restores_old_binding(tmp_path: Path) -> None:
    store = _ClearBoomStore(tmp_path / "control.sqlite")
    harness = FakeHarness("reply")
    manager = SessionManager(store, harness)
    manager.start()
    try:
        manager.send("sess-1", "op-before-clear-boom", "hello")
        assert manager.wait_until_idle()
        before = manager.list_messages("sess-1")
        assert before
        binding = store.get_harness_binding("sess-1")
        assert binding is not None and binding.binding_id
        old_binding = binding.binding_id
        assert old_binding == "fake-sess-1"
        try:
            manager.clear_history("sess-1", "op-clear-boom")
        except RuntimeError as exc:
            assert str(exc) == "clear boom"
        else:
            raise AssertionError("expected store failure")
        restored = store.get_harness_binding("sess-1")
        assert restored is not None
        assert restored.binding_id == old_binding
        assert manager.list_messages("sess-1") == before
        harness.resume_session("sess-1", old_binding)
        with pytest.raises(HarnessNotFound):
            harness.resume_session("sess-1", "fake-sess-1-2")
        harness.resume_session("sess-1", old_binding)
    finally:
        manager.close()
        store.close()


def test_history_clear_save_failure_restores_old_binding(tmp_path: Path) -> None:
    store = _SaveBoomStore(tmp_path / "control.sqlite")
    harness = FakeHarness("reply")
    manager = SessionManager(store, harness)
    manager.start()
    try:
        binding = store.get_harness_binding("sess-1")
        assert binding is not None and binding.binding_id
        old_binding = binding.binding_id
        assert old_binding == "fake-sess-1"
        store.fail_next_save = True
        try:
            manager.clear_history("sess-1", "op-clear-save-boom")
        except RuntimeError as exc:
            assert str(exc) == "save boom"
        else:
            raise AssertionError("expected save failure")
        restored = store.get_harness_binding("sess-1")
        assert restored is not None
        assert restored.binding_id == old_binding
        harness.resume_session("sess-1", old_binding)
        with pytest.raises(HarnessNotFound):
            harness.resume_session("sess-1", "fake-sess-1-2")
        harness.resume_session("sess-1", old_binding)
    finally:
        manager.close()
        store.close()
