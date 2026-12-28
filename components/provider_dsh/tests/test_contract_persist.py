"""Persistence contract: resume after SIGKILL keeps turn-1 history."""

from __future__ import annotations

import time

import pytest
from testing.fakes.llm_mock import LlmMock

from harness.api import HarnessInvalid, HarnessNotFound, TurnCompleted
from provider_dsh.api import DshHarness

from .helpers import collect_turn, terminal_events


def test_resume_after_sigkill_keeps_turn_history(harness: DshHarness, llm_mock: LlmMock) -> None:
    llm_mock.enqueue("success", text="assistant-one")
    binding = harness.open_session("sess-1")
    events = collect_turn(harness, "sess-1", "run-1", "user-one")
    assert terminal_events(events) == [TurnCompleted(run_id="run-1", text="assistant-one")]
    time.sleep(0.005)
    harness.kill()
    restarted = DshHarness(
        dsh_home=harness.dsh_home,
        workspace=harness.workspace,
        llm_base_url=llm_mock.base_url,
    )
    restarted.start()
    try:
        listed = restarted.list_bindings()
        assert binding in listed
        restarted.resume_session("sess-1", binding)
        assert restarted.recorded_updates() == ()
        llm_mock.enqueue("success", text="assistant-two")
        events2 = collect_turn(restarted, "sess-1", "run-2", "user-two")
        assert isinstance(events2[-1], TurnCompleted)
        body = llm_mock.requests[-1]
        blob = str(body)
        assert "user-one" in blob
        assert "assistant-one" in blob
        assert "user-two" in blob
    finally:
        restarted.stop()


def test_same_tick_sigkill_after_end_turn_still_resumes(
    harness: DshHarness, llm_mock: LlmMock
) -> None:
    llm_mock.enqueue("success", text="durable-now")
    binding = harness.open_session("sess-tick")
    events = collect_turn(harness, "sess-tick", "run-1", "persist-me")
    assert isinstance(events[-1], TurnCompleted)
    harness.kill()
    restarted = DshHarness(
        dsh_home=harness.dsh_home,
        workspace=harness.workspace,
        llm_base_url=llm_mock.base_url,
    )
    restarted.start()
    try:
        restarted.resume_session("sess-tick", binding)
        llm_mock.enqueue("success", text="second")
        collect_turn(restarted, "sess-tick", "run-2", "again")
        blob = str(llm_mock.requests[-1])
        assert "persist-me" in blob
        assert "durable-now" in blob
    finally:
        restarted.stop()


def test_resume_rejects_binding_mismatch(harness: DshHarness, llm_mock: LlmMock) -> None:
    llm_mock.enqueue("success", text="one")
    old_binding = harness.open_session("sess-1")
    collect_turn(harness, "sess-1", "run-1", "hello")
    new_binding = harness.open_session("sess-1")
    assert new_binding != old_binding
    with pytest.raises(HarnessInvalid):
        harness.resume_session("sess-1", old_binding)


def test_resume_old_binding_after_uncommitted_new_session(
    harness: DshHarness,
    llm_mock: LlmMock,
) -> None:
    llm_mock.enqueue("success", text="kept")
    old_binding = harness.open_session("sess-1")
    collect_turn(harness, "sess-1", "run-1", "remember-me")
    new_binding = harness.open_session("sess-1")
    assert new_binding != old_binding
    harness.close_binding(new_binding)
    harness.delete_binding(new_binding)
    harness.resume_session("sess-1", old_binding)
    llm_mock.enqueue("success", text="after-rollback")
    collect_turn(harness, "sess-1", "run-2", "again")
    blob = str(llm_mock.requests[-1])
    assert "remember-me" in blob
    assert "kept" in blob


def test_adopt_binding_rejects_unknown_closed_foreign_and_undurable(
    harness: DshHarness,
    llm_mock: LlmMock,
) -> None:
    llm_mock.enqueue("success", text="adopt")
    binding = harness.open_session("sess-adopt")
    collect_turn(harness, "sess-adopt", "run-1", "hello")
    harness.adopt_binding("sess-adopt", binding)
    with pytest.raises(HarnessNotFound):
        harness.adopt_binding("sess-adopt", "missing-binding")
    other = harness.open_session("sess-other")
    with pytest.raises(HarnessInvalid):
        harness.adopt_binding("sess-adopt", other)
    harness.close_binding(binding)
    with pytest.raises(HarnessNotFound):
        harness.adopt_binding("sess-adopt", binding)
    live = harness.open_session("sess-durable")
    durable = object.__getattribute__(harness, "_durable")
    assert isinstance(durable, dict)
    durable["sess-durable"] = False
    with pytest.raises(HarnessNotFound):
        harness.adopt_binding("sess-durable", live)
