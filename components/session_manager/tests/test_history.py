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


def test_history_clear_logs_delete_failure_after_commit(store: ControlStore) -> None:
    harness = _DeleteFailHarness("reply")
    manager = SessionManager(store, harness)
    manager.start()
    try:
        manager.send("sess-1", "op-clear-fail", "hello")
        assert manager.wait_until_idle()
        result = manager.clear_history("sess-1", "op-clear-fail-clear")
        assert result.cleared is True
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
    def history_clear_and_rebind(
        self,
        session_id: str,
        new_binding: str,
        operation_id: str | None = None,
        *,
        durable: bool = True,
    ) -> HistoryClearResult:
        del session_id, new_binding, operation_id, durable
        raise RuntimeError("clear boom")


def test_history_clear_missing_old_binding_still_succeeds(store: ControlStore) -> None:
    harness = _MissingOldCloseHarness()
    manager = SessionManager(store, harness)
    manager.start()
    try:
        manager.send("sess-1", "op-before-missing", "hello")
        assert manager.wait_until_idle()
        binding = store.get_harness_binding("sess-1")
        assert binding is not None and binding.binding_id
        old_binding = binding.binding_id
        harness.missing_binding = old_binding
        first = manager.clear_history("sess-1", "op-clear-missing")
        assert first.cleared is True
        assert manager.list_messages("sess-1") == ()
        replay = manager.clear_history("sess-1", "op-clear-missing")
        assert replay.cleared is True
        new_binding = store.get_harness_binding("sess-1")
        assert new_binding is not None and new_binding.binding_id
        harness.resume_session("sess-1", new_binding.binding_id)
        with pytest.raises(HarnessNotFound):
            harness.close_binding(old_binding)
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
            harness.close_binding("fake-sess-1-2")
        accepted = manager.send("sess-1", "op-after-clear-boom", "again")
        assert manager.wait_until_idle()
        assert store.get_run(accepted.run_id).status == "completed"
        after = store.get_harness_binding("sess-1")
        assert after is not None
        assert after.binding_id == old_binding
        manager.start()
        restarted = manager.send("sess-1", "op-after-clear-boom-restart", "restart")
        assert manager.wait_until_idle()
        assert store.get_run(restarted.run_id).status == "completed"
    finally:
        manager.close()
        store.close()


def test_history_clear_success_replay_keeps_new_binding(store: ControlStore) -> None:
    manager, harness, _events = start_manager(store, "reply")
    try:
        manager.send("sess-1", "op-before-success-clear", "hello")
        assert manager.wait_until_idle()
        first = manager.clear_history("sess-1", "op-clear-success")
        assert first.cleared is True
        assert manager.list_messages("sess-1") == ()
        binding = store.get_harness_binding("sess-1")
        assert binding is not None and binding.binding_id
        new_binding = binding.binding_id
        assert new_binding != "fake-sess-1"
        replay = manager.clear_history("sess-1", "op-clear-success")
        assert replay.cleared is True
        again = store.get_harness_binding("sess-1")
        assert again is not None
        assert again.binding_id == new_binding
        harness.resume_session("sess-1", new_binding)
        accepted = manager.send("sess-1", "op-after-success-clear", "again")
        assert manager.wait_until_idle()
        assert store.get_run(accepted.run_id).status == "completed"
        manager.start()
        restarted = manager.send("sess-1", "op-after-success-clear-restart", "restart")
        assert manager.wait_until_idle()
        assert store.get_run(restarted.run_id).status == "completed"
    finally:
        manager.close()


class _DiskHarness(FakeHarness):
    def __init__(self, home: Path) -> None:
        super().__init__("reply")
        self.home = home
        self.fail_close: str | None = None
        self.home.mkdir(parents=True, exist_ok=True)

    def open_session(self, session_id: str) -> str:
        binding_id = super().open_session(session_id)
        (self.home / binding_id).mkdir(parents=True, exist_ok=True)
        return binding_id

    def close_binding(self, binding_id: str) -> None:
        if self.fail_close is not None and binding_id == self.fail_close:
            raise HarnessUnavailable("close timed out")
        super().close_binding(binding_id)

    def delete_binding(self, binding_id: str) -> None:
        super().delete_binding(binding_id)
        target = self.home / binding_id
        if target.is_dir():
            target.rmdir()


def test_history_clear_close_unavailable_still_deletes_old_session(
    store: ControlStore,
    tmp_path: Path,
) -> None:
    home = tmp_path / "dsh-home" / "sessions"
    harness = _DiskHarness(home)
    manager = SessionManager(store, harness)
    manager.start()
    try:
        manager.send("sess-1", "op-before-close-unavail", "hello")
        assert manager.wait_until_idle()
        binding = store.get_harness_binding("sess-1")
        assert binding is not None and binding.binding_id
        old_binding = binding.binding_id
        assert (home / old_binding).is_dir()
        harness.fail_close = old_binding
        result = manager.clear_history("sess-1", "op-clear-close-unavail")
        assert result.cleared is True
        assert manager.list_messages("sess-1") == ()
        assert not (home / old_binding).exists()
        new_binding = store.get_harness_binding("sess-1")
        assert new_binding is not None and new_binding.binding_id
        assert (home / new_binding.binding_id).is_dir()
    finally:
        manager.close()


class _ApprovalBoomStore(ControlStore):
    def history_clear_and_rebind(
        self,
        session_id: str,
        new_binding: str,
        operation_id: str | None = None,
        *,
        durable: bool = True,
    ) -> HistoryClearResult:
        self._crash_during_rebind = True
        return super().history_clear_and_rebind(
            session_id,
            new_binding,
            operation_id,
            durable=durable,
        )


def test_history_clear_approval_txn_failure_keeps_old_binding(tmp_path: Path) -> None:
    store = _ApprovalBoomStore(tmp_path / "control.sqlite")
    harness = FakeHarness("reply")
    manager = SessionManager(store, harness)
    manager.start()
    try:
        manager.send("sess-1", "op-before-approval-boom", "hello")
        assert manager.wait_until_idle()
        store.insert_approval("inv-clear", "sess-1", "needs_approval", "{}")
        before = manager.list_messages("sess-1")
        binding = store.get_harness_binding("sess-1")
        assert binding is not None and binding.binding_id
        old_binding = binding.binding_id
        try:
            manager.clear_history("sess-1", "op-clear-approval-boom")
        except RuntimeError as exc:
            assert "history.clear_and_rebind" in str(exc)
        else:
            raise AssertionError("expected transactional clear failure")
        assert manager.list_messages("sess-1") == before
        restored = store.get_harness_binding("sess-1")
        assert restored is not None
        assert restored.binding_id == old_binding
        pending = store.list_pending_approvals("sess-1")
        assert len(pending) == 1
        harness.resume_session("sess-1", old_binding)
        manager.start()
        restarted = manager.send("sess-1", "op-after-approval-boom-restart", "restart")
        assert manager.wait_until_idle()
        assert store.get_run(restarted.run_id).status == "completed"
    finally:
        manager.close()
        store.close()


class _DiscardFailHarness(FakeHarness):
    def close_binding(self, binding_id: str) -> None:
        if binding_id != "fake-sess-1":
            raise HarnessUnavailable("close new failed")
        super().close_binding(binding_id)

    def delete_binding(self, binding_id: str) -> None:
        if binding_id != "fake-sess-1":
            raise HarnessUnavailable("delete new failed")
        super().delete_binding(binding_id)


def test_history_clear_discard_failure_restores_current_binding(tmp_path: Path) -> None:
    store = _ClearBoomStore(tmp_path / "control.sqlite")
    harness = _DiscardFailHarness("reply")
    manager = SessionManager(store, harness)
    manager.start()
    try:
        binding = store.get_harness_binding("sess-1")
        assert binding is not None and binding.binding_id == "fake-sess-1"
        try:
            manager.clear_history("sess-1", "op-clear-discard-fail")
        except RuntimeError as exc:
            assert str(exc) == "clear boom"
        else:
            raise AssertionError("expected store failure")
        restored = store.get_harness_binding("sess-1")
        assert restored is not None
        assert restored.binding_id == "fake-sess-1"
        harness.resume_session("sess-1", "fake-sess-1")
        manager.start()
        accepted = manager.send("sess-1", "op-after-discard-fail", "again")
        assert manager.wait_until_idle()
        assert store.get_run(accepted.run_id).status == "completed"
    finally:
        manager.close()
        store.close()
