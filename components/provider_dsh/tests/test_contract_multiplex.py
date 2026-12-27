"""DshHarness multiplexes concurrent turns by sessionId."""

from __future__ import annotations

import threading

from testing.fakes.llm_mock import LlmMock

from harness.api import TurnCancelled, TurnCompleted
from provider_dsh.api import DshHarness

from .helpers import collect_turn


def test_harness_concurrent_turns_and_cancel_isolation(
    harness: DshHarness,
    llm_mock: LlmMock,
) -> None:
    harness.open_session("sess-a")
    harness.open_session("sess-b")
    llm_mock.enqueue("stall", after_stall="success", text="after-a")
    llm_mock.enqueue("stall", after_stall="success", text="after-b")
    bucket_a: list[object] = []
    bucket_b: list[object] = []

    def _run_a() -> None:
        bucket_a.extend(collect_turn(harness, "sess-a", "run-a", "alpha"))

    def _run_b() -> None:
        bucket_b.extend(collect_turn(harness, "sess-b", "run-b", "beta"))

    worker_a = threading.Thread(target=_run_a)
    worker_b = threading.Thread(target=_run_b)
    worker_a.start()
    worker_b.start()
    llm_mock.wait_for_request(2, timeout_s=15)
    harness.cancel_turn("sess-a", "run-a")
    worker_a.join(timeout=20)
    assert not worker_a.is_alive()
    assert bucket_a
    assert isinstance(bucket_a[-1], TurnCancelled)
    llm_mock.release_stall()
    worker_b.join(timeout=20)
    assert not worker_b.is_alive()
    assert bucket_b
    assert isinstance(bucket_b[-1], TurnCompleted)
    counted = harness.late_updates_after_cancel()
    llm_mock.enqueue("success", text="after-follow")
    follow = collect_turn(harness, "sess-a", "run-a-2", "again")
    assert isinstance(follow[-1], TurnCompleted)
    assert harness.late_updates_after_cancel() == counted
