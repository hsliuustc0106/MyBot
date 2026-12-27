from __future__ import annotations

from pathlib import Path

import pytest
from testing.fakes.harness_fake import FakeHarness

from control_store.api import ControlStore
from harness.api import HarnessNotFound, HarnessSessionOwned, HarnessUnavailable
from host_api.api import HostApi
from host_mcp.api import HostMcpServer
from session_manager.api import SessionManager


class _OwnedHarness(FakeHarness):
    def resume_session(self, session_id: str, binding_id: str) -> None:
        del session_id, binding_id
        raise HarnessSessionOwned()


class _UnavailableHarness(FakeHarness):
    def resume_session(self, session_id: str, binding_id: str) -> None:
        del session_id, binding_id
        raise HarnessUnavailable("temporary harness fault")


class _MissingHarness(FakeHarness):
    def resume_session(self, session_id: str, binding_id: str) -> None:
        del session_id, binding_id
        raise HarnessNotFound()


class _FlipHarness(FakeHarness):
    def __init__(self) -> None:
        super().__init__("reply")
        self.fail_resume: Exception | None = None
        self.fail_open = False
        self._opens = 0

    def open_session(self, session_id: str) -> str:
        self._opens += 1
        if self.fail_open and self._opens > 1:
            raise HarnessUnavailable("open failed")
        return super().open_session(session_id)

    def resume_session(self, session_id: str, binding_id: str) -> None:
        if self.fail_resume is not None:
            raise self.fail_resume
        super().resume_session(session_id, binding_id)


def _drop_opened(manager: SessionManager) -> None:
    opened = object.__getattribute__(manager, "_opened_sessions")
    if isinstance(opened, set):
        opened.clear()


def test_resume_owned_does_not_overwrite_binding(store: ControlStore) -> None:
    store.save_harness_binding("sess-1", "bind-keep", durable=True)
    manager = SessionManager(store, _OwnedHarness("reply"))
    try:
        with pytest.raises(HarnessSessionOwned) as raised:
            manager.start()
        assert raised.value.code == "SESSION_ALREADY_OWNED"
        binding = store.get_harness_binding("sess-1")
        assert binding is not None
        assert binding.binding_id == "bind-keep"
    finally:
        manager.close()


def test_resume_unavailable_does_not_overwrite_binding(store: ControlStore) -> None:
    store.save_harness_binding("sess-1", "bind-keep", durable=True)
    manager = SessionManager(store, _UnavailableHarness("reply"))
    try:
        with pytest.raises(HarnessUnavailable) as raised:
            manager.start()
        assert raised.value.code == "UNAVAILABLE"
        binding = store.get_harness_binding("sess-1")
        assert binding is not None
        assert binding.binding_id == "bind-keep"
    finally:
        manager.close()


def test_resume_not_found_opens_new_binding(store: ControlStore) -> None:
    store.save_harness_binding("sess-1", "bind-missing", durable=True)
    manager = SessionManager(store, _MissingHarness("reply"))
    try:
        manager.start()
        binding = store.get_harness_binding("sess-1")
        assert binding is not None
        assert binding.binding_id == "fake-sess-1"
    finally:
        manager.close()


def test_send_resume_owned_fails_run_and_unblocks_session(store: ControlStore) -> None:
    harness = _FlipHarness()
    manager = SessionManager(store, harness)
    manager.start()
    try:
        binding = store.get_harness_binding("sess-1")
        assert binding is not None and binding.binding_id
        _drop_opened(manager)
        harness.fail_resume = HarnessSessionOwned()
        with pytest.raises(HarnessSessionOwned):
            manager.send("sess-1", "op-owned", "hello")
        failed = store.get_run("run-op-owned")
        assert failed.status == "failed"
        with pytest.raises(HarnessSessionOwned):
            manager.send("sess-1", "op-owned", "hello")
        replayed = store.get_run("run-op-owned")
        assert replayed.status == "failed"
        harness.fail_resume = None
        accepted = manager.send("sess-1", "op-after-owned", "again")
        assert accepted.replayed is False
        assert manager.wait_until_idle()
        assert store.get_run(accepted.run_id).status == "completed"
    finally:
        manager.close()


def test_send_resume_unavailable_fails_run_and_unblocks_session(store: ControlStore) -> None:
    harness = _FlipHarness()
    manager = SessionManager(store, harness)
    manager.start()
    try:
        binding = store.get_harness_binding("sess-1")
        assert binding is not None and binding.binding_id
        _drop_opened(manager)
        harness.fail_resume = HarnessUnavailable("temporary harness fault")
        with pytest.raises(HarnessUnavailable):
            manager.send("sess-1", "op-unavail", "hello")
        failed = store.get_run("run-op-unavail")
        assert failed.status == "failed"
        with pytest.raises(HarnessUnavailable):
            manager.send("sess-1", "op-unavail", "hello")
        replayed = store.get_run("run-op-unavail")
        assert replayed.status == "failed"
        harness.fail_resume = None
        accepted = manager.send("sess-1", "op-after-unavail", "again")
        assert manager.wait_until_idle()
        assert store.get_run(accepted.run_id).status == "completed"
    finally:
        manager.close()


def test_continuation_resume_failure_fails_run(tmp_path: Path) -> None:
    store = ControlStore(tmp_path / "control.sqlite")
    mcp = HostMcpServer(store, HostApi(), test_tools=True)
    mcp.start()
    harness = _FlipHarness()
    manager = SessionManager(store, harness, host_mcp=mcp)
    manager.start()
    try:
        store.insert_approval("inv-fail", "sess-1", "needs_approval", '{"note":"z"}')
        binding = store.get_harness_binding("sess-1")
        assert binding is not None and binding.binding_id
        _drop_opened(manager)
        harness.fail_resume = HarnessUnavailable("temporary harness fault")
        with pytest.raises(HarnessUnavailable):
            manager.resolve_approval("sess-1", "inv-fail", "approve", "op-approve")
        failed = store.get_run("run-cont-op-approve")
        assert failed.status == "failed"
        harness.fail_resume = None
        accepted = manager.send("sess-1", "op-after-cont", "again")
        assert manager.wait_until_idle()
        assert store.get_run(accepted.run_id).status == "completed"
    finally:
        manager.close()
        mcp.stop()
        store.close()


def test_clear_history_open_failure_surfaces(store: ControlStore) -> None:
    harness = _FlipHarness()
    manager = SessionManager(store, harness)
    manager.start()
    try:
        manager.send("sess-1", "op-before-clear", "hello")
        assert manager.wait_until_idle()
        before = manager.list_messages("sess-1")
        assert before
        harness.fail_open = True
        with pytest.raises(HarnessUnavailable):
            manager.clear_history("sess-1", "op-clear-fail")
        assert manager.list_messages("sess-1") == before
        harness.fail_open = False
        accepted = manager.send("sess-1", "op-after-clear", "again")
        assert manager.wait_until_idle()
        assert store.get_run(accepted.run_id).status == "completed"
    finally:
        manager.close()
