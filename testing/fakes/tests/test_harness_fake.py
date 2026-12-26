"""Each scripted fake-harness behaviour emits the expected turn events."""

from __future__ import annotations

import threading
import time

from harness.api import (
    HarnessNotFound,
    TurnCancelled,
    TurnChunk,
    TurnCompleted,
    TurnFailed,
    TurnInterrupted,
    is_terminal_event,
)
from testing.fakes.harness_fake import FakeHarness, as_port


def _collect(fake: FakeHarness, session_id: str = "sess-1", run_id: str = "run-1") -> list[object]:
    fake.open_session(session_id)
    return list(fake.start_turn(session_id, run_id, "hello"))


def test_reply_streams_chunks_then_completed() -> None:
    fake = FakeHarness("reply", reply_text="abcd", chunk_size=2)
    events = _collect(fake)
    chunks = [event for event in events if isinstance(event, TurnChunk)]
    assert [chunk.delta for chunk in chunks] == ["ab", "cd"]
    assert events[-1] == TurnCompleted(run_id="run-1", text="abcd")
    terminal = events[-1]
    assert isinstance(terminal, TurnCompleted)
    assert is_terminal_event(terminal)


def test_stall_waits_for_cancel() -> None:
    fake = FakeHarness("stall")
    fake.open_session("sess-1")
    collected: list[object] = []

    def _run() -> None:
        collected.extend(fake.start_turn("sess-1", "run-1", "hello"))

    worker = threading.Thread(target=_run)
    worker.start()
    time.sleep(0.05)
    fake.cancel_turn("sess-1", "run-1")
    worker.join(timeout=2)
    assert not worker.is_alive()
    assert isinstance(collected[0], TurnChunk)
    assert collected[-1] == TurnCancelled(run_id="run-1")


def test_cancel_latency_delays_cancelled_event() -> None:
    fake = FakeHarness("cancel_latency", cancel_delay_s=0.05)
    fake.open_session("sess-1")
    collected: list[object] = []

    def _run() -> None:
        collected.extend(fake.start_turn("sess-1", "run-1", "hello"))

    worker = threading.Thread(target=_run)
    started = time.monotonic()
    worker.start()
    time.sleep(0.02)
    fake.cancel_turn("sess-1", "run-1")
    worker.join(timeout=2)
    elapsed = time.monotonic() - started
    assert elapsed >= 0.05
    assert collected[-1] == TurnCancelled(run_id="run-1")


def test_fail_emits_failed_without_text_payload() -> None:
    events = _collect(FakeHarness("fail"))
    assert events[-1] == TurnFailed(
        run_id="run-1",
        code="UNAVAILABLE",
        message="scripted failure",
    )


def test_crash_mid_turn_interrupts() -> None:
    events = _collect(FakeHarness("crash_mid_turn"))
    assert events[0] == TurnChunk(run_id="run-1", seq=1, delta="par")
    assert events[-1] == TurnInterrupted(run_id="run-1", reason="crash_mid_turn")


def test_complete_but_not_durable_marks_binding() -> None:
    fake = FakeHarness("complete_but_not_durable", reply_text="ok", chunk_size=2)
    events = _collect(fake)
    assert events[-1] == TurnCompleted(run_id="run-1", text="ok")
    assert fake.binding_is_durable("sess-1") is False
    try:
        fake.resume_session("sess-1", "fake-sess-1")
    except HarnessNotFound:
        return
    raise AssertionError("resume should fail when the binding is not durable")


def test_late_chunks_after_cancel_still_cancels() -> None:
    fake = FakeHarness("late_chunks_after_cancel")
    fake.open_session("sess-1")
    collected: list[object] = []

    def _run() -> None:
        collected.extend(fake.start_turn("sess-1", "run-1", "hello"))

    worker = threading.Thread(target=_run)
    worker.start()
    time.sleep(0.05)
    fake.cancel_turn("sess-1", "run-1")
    worker.join(timeout=2)
    chunks = [event for event in collected if isinstance(event, TurnChunk)]
    assert [chunk.seq for chunk in chunks] == [1, 2]
    assert collected[-1] == TurnCancelled(run_id="run-1")


def test_cancel_before_start_turn_is_preserved() -> None:
    fake = FakeHarness("stall")
    fake.open_session("sess-1")
    fake.cancel_turn("sess-1", "run-early")
    events = list(fake.start_turn("sess-1", "run-early", "hello"))
    assert events[-1] == TurnCancelled(run_id="run-early")


def test_fake_satisfies_harness_port() -> None:
    fake = FakeHarness("reply")
    port = as_port(fake)
    assert port.open_session("sess-1") == "fake-sess-1"
