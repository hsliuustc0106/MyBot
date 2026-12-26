"""Cancel during a stalled model request."""

from __future__ import annotations

import threading
import time

from testing.fakes.llm_mock import LlmMock

from harness.api import TurnCancelled, TurnCompleted
from provider_dsh.api import DshHarness

from .helpers import as_turn_events, collect_turn, terminal_events


def test_cancel_stalled_request_then_continue(harness: DshHarness, llm_mock: LlmMock) -> None:
    llm_mock.enqueue("stall")
    harness.open_session("sess-cancel")
    events: list[object] = []

    def _run() -> None:
        events.extend(collect_turn(harness, "sess-cancel", "run-1", "please wait"))

    worker = threading.Thread(target=_run)
    worker.start()
    llm_mock.wait_for_request(1)
    harness.cancel_turn("sess-cancel", "run-1")
    worker.join(timeout=20)
    assert not worker.is_alive()
    terminals = terminal_events(as_turn_events(events))
    assert terminals == [TurnCancelled(run_id="run-1")]
    time.sleep(0.05)
    assert len(llm_mock.requests) == 1
    llm_mock.release_stall()
    llm_mock.enqueue("success", text="after-cancel")
    follow = collect_turn(harness, "sess-cancel", "run-2", "continue")
    assert follow[-1] == TurnCompleted(run_id="run-2", text="after-cancel")
