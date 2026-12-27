"""Delete only after close, holding flock, and hide the session afterwards."""

from __future__ import annotations

import pytest
from testing.fakes.llm_mock import LlmMock

from harness.api import HarnessInvalid, HarnessNotFound, HarnessUnavailable
from provider_dsh.api import DshHarness
from provider_dsh.home import find_session_dir

from .helpers import acp_client, collect_turn


def test_delete_after_close_hides_session(harness: DshHarness, llm_mock: LlmMock) -> None:
    llm_mock.enqueue("success", text="bye")
    binding = harness.open_session("sess-del")
    collect_turn(harness, "sess-del", "run-1", "hello")
    harness.close_session("sess-del")
    assert find_session_dir(harness.dsh_home, binding) is not None
    harness.delete_session("sess-del")
    assert find_session_dir(harness.dsh_home, binding) is None
    assert binding not in harness.list_bindings()
    with pytest.raises(HarnessNotFound):
        harness.resume_session("sess-del", binding)


def test_delete_while_active_fails(harness: DshHarness, llm_mock: LlmMock) -> None:
    llm_mock.enqueue("success", text="live")
    binding = harness.open_session("sess-live")
    collect_turn(harness, "sess-live", "run-1", "hello")
    with pytest.raises(HarnessInvalid):
        harness.delete_session("sess-live")
    assert find_session_dir(harness.dsh_home, binding) is not None


def test_delete_binding_removes_disk_when_close_failed(
    harness: DshHarness,
    llm_mock: LlmMock,
) -> None:
    llm_mock.enqueue("success", text="old")
    old_binding = harness.open_session("sess-del")
    collect_turn(harness, "sess-del", "run-1", "hello")
    new_binding = harness.open_session("sess-del")
    assert new_binding != old_binding
    assert find_session_dir(harness.dsh_home, old_binding) is not None

    def _fail_close(session_id: str) -> None:
        del session_id
        raise HarnessUnavailable("close failed")

    client = acp_client(harness)
    original = client.close_session
    client.close_session = _fail_close
    try:
        with pytest.raises(HarnessUnavailable):
            harness.close_binding(old_binding)
    finally:
        client.close_session = original
    harness.delete_binding(old_binding)
    assert find_session_dir(harness.dsh_home, old_binding) is None
    assert find_session_dir(harness.dsh_home, new_binding) is not None


def test_delete_binding_removes_disk_when_not_in_process(
    harness: DshHarness,
    llm_mock: LlmMock,
) -> None:
    llm_mock.enqueue("success", text="old")
    old_binding = harness.open_session("sess-del")
    collect_turn(harness, "sess-del", "run-1", "hello")
    new_binding = harness.open_session("sess-del")
    assert new_binding != old_binding
    harness.delete_binding(old_binding)
    assert find_session_dir(harness.dsh_home, old_binding) is None
    assert find_session_dir(harness.dsh_home, new_binding) is not None


def test_delete_current_binding_after_failed_close_keeps_disk(
    harness: DshHarness,
    llm_mock: LlmMock,
) -> None:
    llm_mock.enqueue("success", text="live")
    binding = harness.open_session("sess-live")
    collect_turn(harness, "sess-live", "run-1", "hello")

    def _fail_close(session_id: str) -> None:
        del session_id
        raise HarnessUnavailable("close failed")

    client = acp_client(harness)
    original = client.close_session
    client.close_session = _fail_close
    try:
        with pytest.raises(HarnessUnavailable):
            harness.close_binding(binding)
    finally:
        client.close_session = original
    with pytest.raises(HarnessInvalid):
        harness.delete_binding(binding)
    assert find_session_dir(harness.dsh_home, binding) is not None


def test_resume_deleted_binding_raises_not_found(
    harness: DshHarness,
    llm_mock: LlmMock,
) -> None:
    llm_mock.enqueue("success", text="bye")
    binding = harness.open_session("sess-del")
    collect_turn(harness, "sess-del", "run-1", "hello")
    harness.close_session("sess-del")
    harness.delete_session("sess-del")
    assert find_session_dir(harness.dsh_home, binding) is None
    with pytest.raises(HarnessNotFound):
        harness.resume_session("sess-del", binding)
