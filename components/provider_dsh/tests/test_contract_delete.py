"""Delete only after close, holding flock, and hide the session afterwards."""

from __future__ import annotations

import pytest
from testing.fakes.llm_mock import LlmMock

from harness.api import HarnessInvalid, HarnessNotFound
from provider_dsh.api import DshHarness
from provider_dsh.home import find_session_dir

from .helpers import collect_turn


def test_delete_after_close_hides_session(harness: DshHarness, llm_mock: LlmMock) -> None:
    llm_mock.enqueue("success", text="bye")
    binding = harness.open_session("sess-del")
    collect_turn(harness, "sess-del", "run-1", "hello")
    harness.close_session("sess-del")
    assert find_session_dir(harness.dsh_home, binding) is not None
    harness.delete_session("sess-del")
    assert find_session_dir(harness.dsh_home, binding) is None
    assert binding not in harness.list_bindings()
    with pytest.raises((HarnessNotFound, Exception)):
        harness.resume_session("sess-del", binding)


def test_delete_while_active_fails(harness: DshHarness, llm_mock: LlmMock) -> None:
    llm_mock.enqueue("success", text="live")
    binding = harness.open_session("sess-live")
    collect_turn(harness, "sess-live", "run-1", "hello")
    with pytest.raises(HarnessInvalid):
        harness.delete_session("sess-live")
    assert find_session_dir(harness.dsh_home, binding) is not None
