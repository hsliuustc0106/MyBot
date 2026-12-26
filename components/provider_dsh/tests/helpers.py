"""Helpers for real-DSH contract tests."""

from __future__ import annotations

from harness.api import (
    TurnCancelled,
    TurnChunk,
    TurnCompleted,
    TurnEvent,
    TurnFailed,
    TurnInterrupted,
    is_terminal_event,
)
from provider_dsh.api import DshHarness


def collect_turn(harness: DshHarness, session_id: str, run_id: str, text: str) -> list[TurnEvent]:
    return list(harness.start_turn(session_id, run_id, text))


def as_turn_events(events: list[object]) -> list[TurnEvent]:
    typed: list[TurnEvent] = []
    for event in events:
        if isinstance(
            event,
            (TurnChunk, TurnCompleted, TurnFailed, TurnCancelled, TurnInterrupted),
        ):
            typed.append(event)
    return typed


def terminal_events(events: list[TurnEvent]) -> list[TurnEvent]:
    return [event for event in events if is_terminal_event(event)]


def streamed_text(events: list[TurnEvent]) -> str:
    return "".join(event.delta for event in events if isinstance(event, TurnChunk))
