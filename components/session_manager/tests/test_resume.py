from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path

import pytest
from testing.fakes.harness_fake import FakeHarness

from control_store.api import ControlStore
from harness.api import (
    HarnessNotFound,
    HarnessSessionOwned,
    HarnessUnavailable,
    TurnEvent,
    TurnFailed,
)
from host_api.api import open_host_api
from host_mcp.api import HostMcpServer
from session_manager.api import SessionManager
from session_manager.tests.conftest import start_manager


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
        self.fail_resume: BaseException | None = None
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
        failed_messages = [
            item
            for item in store.list_visible_messages("sess-1")
            if item.role == "assistant" and item.status == "failed"
        ]
        assert failed_messages
        assert failed_messages[-1].unstarted is True
        assert failed_messages[-1].error_message == "session already owned"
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
    mcp = HostMcpServer(store, open_host_api(tmp_path / "todos.sqlite"), test_tools=True)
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
        mcp.api.todos.close()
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
        before_binding = store.get_harness_binding("sess-1")
        assert before_binding is not None and before_binding.binding_id
        old_binding = before_binding.binding_id
        harness.fail_open = True
        with pytest.raises(HarnessUnavailable):
            manager.clear_history("sess-1", "op-clear-fail")
        assert manager.list_messages("sess-1") == before
        after_binding = store.get_harness_binding("sess-1")
        assert after_binding is not None
        assert after_binding.binding_id == old_binding
        harness.resume_session("sess-1", old_binding)
        harness.fail_open = False
        accepted = manager.send("sess-1", "op-after-clear", "again")
        assert manager.wait_until_idle()
        assert store.get_run(accepted.run_id).status == "completed"
    finally:
        manager.close()


def test_replay_completed_operation_after_later_unstarted_failure(store: ControlStore) -> None:
    harness = _FlipHarness()
    manager = SessionManager(store, harness)
    manager.start()
    try:
        first = manager.send("sess-1", "op-x", "hello")
        assert first.replayed is False
        assert manager.wait_until_idle()
        assert store.get_run(first.run_id).status == "completed"
        _drop_opened(manager)
        harness.fail_resume = HarnessUnavailable("temporary harness fault")
        with pytest.raises(HarnessUnavailable):
            manager.send("sess-1", "op-y", "later")
        replayed = manager.send("sess-1", "op-x", "hello")
        assert replayed.replayed is True
        assert replayed.run_id == first.run_id
        assert store.get_run(first.run_id).status == "completed"
    finally:
        manager.close()


def test_replay_async_failed_turn_returns_first_accepted(store: ControlStore) -> None:
    manager, _harness, _events = start_manager(store, "fail")
    try:
        accepted = manager.send("sess-1", "op-async-fail", "hello")
        assert accepted.replayed is False
        assert manager.wait_until_idle()
        failed = store.get_run(accepted.run_id)
        assert failed.status == "failed"
        replayed = manager.send("sess-1", "op-async-fail", "hello")
        assert replayed.replayed is True
        assert replayed.run_id == accepted.run_id
        assert store.get_run(accepted.run_id).status == "failed"
    finally:
        manager.close()


def test_send_runtime_error_fails_run_and_unblocks_session(store: ControlStore) -> None:
    harness = _FlipHarness()
    manager = SessionManager(store, harness)
    manager.start()
    try:
        binding = store.get_harness_binding("sess-1")
        assert binding is not None and binding.binding_id
        _drop_opened(manager)
        secret = "failed to read /home/x/secret"
        harness.fail_resume = RuntimeError(secret)
        with pytest.raises(RuntimeError, match="failed to read"):
            manager.send("sess-1", "op-boom", "hello")
        failed = store.get_run("run-op-boom")
        assert failed.status == "failed"
        failed_messages = [
            item
            for item in store.list_visible_messages("sess-1")
            if item.role == "assistant" and item.status == "failed"
        ]
        assert failed_messages
        assert failed_messages[-1].error_code == "INTERNAL"
        assert failed_messages[-1].unstarted is True
        assert failed_messages[-1].error_message == "internal error"
        assert secret not in (failed_messages[-1].error_message or "")
        harness.fail_resume = None
        accepted = manager.send("sess-1", "op-after-boom", "again")
        assert accepted.replayed is False
        assert manager.wait_until_idle()
        assert store.get_run(accepted.run_id).status == "completed"
    finally:
        manager.close()


def test_send_keyboard_interrupt_fails_run_and_reraises(store: ControlStore) -> None:
    harness = _FlipHarness()
    manager = SessionManager(store, harness)
    manager.start()
    try:
        _drop_opened(manager)
        harness.fail_resume = KeyboardInterrupt()
        with pytest.raises(KeyboardInterrupt):
            manager.send("sess-1", "op-kb", "hello")
        assert store.get_run("run-op-kb").status == "failed"
        harness.fail_resume = None
        accepted = manager.send("sess-1", "op-after-kb", "again")
        assert manager.wait_until_idle()
        assert store.get_run(accepted.run_id).status == "completed"
    finally:
        manager.close()


def test_send_cancelled_error_fails_run_and_reraises(store: ControlStore) -> None:
    harness = _FlipHarness()
    manager = SessionManager(store, harness)
    manager.start()
    try:
        _drop_opened(manager)
        harness.fail_resume = asyncio.CancelledError()
        with pytest.raises(asyncio.CancelledError):
            manager.send("sess-1", "op-cancel-ensure", "hello")
        assert store.get_run("run-op-cancel-ensure").status == "failed"
        harness.fail_resume = None
        accepted = manager.send("sess-1", "op-after-cancel-ensure", "again")
        assert manager.wait_until_idle()
        assert store.get_run(accepted.run_id).status == "completed"
    finally:
        manager.close()


class _SpoofUnstartedHarness(FakeHarness):
    def start_turn(self, session_id: str, run_id: str, text: str) -> Iterator[TurnEvent]:
        del session_id, text
        yield TurnFailed(run_id=run_id, code="UNAVAILABLE", message="unstarted:spoof")


def test_async_failure_text_starting_with_unstarted_is_not_unstarted(
    store: ControlStore,
) -> None:
    harness = _SpoofUnstartedHarness("reply")
    manager = SessionManager(store, harness)
    manager.start()
    try:
        accepted = manager.send("sess-1", "op-spoof", "hello")
        assert accepted.replayed is False
        assert manager.wait_until_idle()
        failed = store.get_run(accepted.run_id)
        assert failed.status == "failed"
        messages = [
            item
            for item in store.list_visible_messages("sess-1")
            if item.role == "assistant" and item.status == "failed"
        ]
        assert messages
        assert messages[-1].unstarted is False
        assert messages[-1].error_message == "unstarted:spoof"
        replayed = manager.send("sess-1", "op-spoof", "hello")
        assert replayed.replayed is True
        assert replayed.run_id == accepted.run_id
    finally:
        manager.close()
