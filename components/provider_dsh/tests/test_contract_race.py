"""Stop versus completion race: one terminal, matching text, session stays usable."""

from __future__ import annotations

import threading
import time

from testing.fakes.llm_mock import LlmMock

from harness.api import TurnCancelled, TurnCompleted
from provider_dsh.api import DshHarness

from .helpers import as_turn_events, collect_turn, streamed_text, terminal_events

_CANCEL_DELAYS_S = (0.0, 0.001, 0.005, 0.01, 0.02, 0.05)


def test_stop_completion_race_sweep(harness: DshHarness, llm_mock: LlmMock) -> None:
    harness.open_session("sess-race")
    index = 0
    for cancel_delay in _CANCEL_DELAYS_S:
        for model_delay in (0.0, 0.02):
            llm_mock.enqueue("slow_success", text=f"race-{index}", delay_s=model_delay)
            events: list[object] = []
            run_id = f"run-{index}"
            prompt = f"prompt-{index}"

            def _run(
                active_run: str = run_id,
                text: str = prompt,
                bucket: list[object] = events,
            ) -> None:
                bucket.extend(collect_turn(harness, "sess-race", active_run, text))

            worker = threading.Thread(target=_run)
            worker.start()
            time.sleep(cancel_delay)
            harness.cancel_turn("sess-race", run_id)
            worker.join(timeout=20)
            assert not worker.is_alive()
            typed = as_turn_events(events)
            terminals = terminal_events(typed)
            assert len(terminals) == 1
            terminal = terminals[0]
            assert isinstance(terminal, (TurnCompleted, TurnCancelled))
            if isinstance(terminal, TurnCompleted):
                assert terminal.text == streamed_text(typed)
            else:
                assert harness.late_updates_after_cancel() == 0
                assert harness.late_updates_after_cancel() == 0
            llm_mock.clear_scripts()
            llm_mock.enqueue("success", text="usable")
            follow = collect_turn(harness, "sess-race", f"follow-{index}", "still-here")
            assert follow[-1] == TurnCompleted(run_id=f"follow-{index}", text="usable")
            index += 1
