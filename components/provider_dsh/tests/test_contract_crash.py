"""SIGKILL mid-request marks the turn interrupted and keeps user input."""

from __future__ import annotations

import threading

from testing.fakes.llm_mock import LlmMock

from harness.api import TurnCompleted, TurnInterrupted
from provider_dsh.api import DshHarness

from .helpers import as_turn_events, collect_turn, terminal_events


def test_sigkill_mid_request_interrupts_then_recovers(
    harness: DshHarness, llm_mock: LlmMock
) -> None:
    llm_mock.enqueue("stall")
    binding = harness.open_session("sess-crash")
    events: list[object] = []

    def _run() -> None:
        events.extend(collect_turn(harness, "sess-crash", "run-1", "keep-this-input"))

    worker = threading.Thread(target=_run)
    worker.start()
    llm_mock.wait_for_request(1)
    harness.kill()
    worker.join(timeout=10)
    terminals = terminal_events(as_turn_events(events))
    assert terminals == [TurnInterrupted(run_id="run-1", reason="dsh disconnected")]
    llm_mock.release_stall()
    restarted = DshHarness(
        dsh_home=harness.dsh_home,
        workspace=harness.workspace,
        llm_base_url=llm_mock.base_url,
    )
    restarted.start()
    try:
        restarted.resume_session("sess-crash", binding)
        llm_mock.enqueue("success", text="recovered")
        follow = collect_turn(restarted, "sess-crash", "run-2", "next")
        assert follow[-1] == TurnCompleted(run_id="run-2", text="recovered")
        blob = str(llm_mock.requests[-1])
        assert "keep-this-input" in blob
    finally:
        restarted.stop()
