"""Stop versus completion race: one terminal, matching text, session stays usable."""

from __future__ import annotations

import threading
import time

from testing.fakes.llm_mock import LlmMock

from harness.api import TurnCancelled, TurnCompleted, is_terminal_event
from provider_dsh.api import DshHarness

from .helpers import as_turn_events, collect_turn, streamed_text, terminal_events


def test_stop_completion_race_sweep(harness: DshHarness, llm_mock: LlmMock) -> None:
    harness.open_session("sess-race")
    for index in range(12):
        delay = 0.0 if index % 2 == 0 else 0.02
        llm_mock.enqueue("slow_success", text=f"race-{index}", delay_s=delay)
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
        if index % 3 == 0:
            time.sleep(0.001)
            harness.cancel_turn("sess-race", f"run-{index}")
        worker.join(timeout=20)
        assert not worker.is_alive()
        typed = as_turn_events(events)
        terminals = terminal_events(typed)
        assert len(terminals) == 1
        terminal = terminals[0]
        if isinstance(terminal, TurnCompleted):
            assert terminal.text == streamed_text(typed)
        elif isinstance(terminal, TurnCancelled):
            assert harness.late_updates_after_cancel() == 0
        else:
            assert is_terminal_event(terminal)
        llm_mock.clear_scripts()
        llm_mock.enqueue("success", text="usable")
        follow = collect_turn(harness, "sess-race", f"follow-{index}", "still-here")
        assert follow[-1] == TurnCompleted(run_id=f"follow-{index}", text="usable")
