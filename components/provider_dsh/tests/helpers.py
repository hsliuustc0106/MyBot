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
from provider_dsh.acp import AcpClient
from provider_dsh.api import DshHarness
from provider_dsh.jsonutil import JsonDict


def collect_turn(harness: DshHarness, session_id: str, run_id: str, text: str) -> list[TurnEvent]:
    return list(harness.start_turn(session_id, run_id, text))


def acp_client(harness: DshHarness) -> AcpClient:
    client = object.__getattribute__(harness, "_client")
    if not isinstance(client, AcpClient):
        raise AssertionError("dsh client is not running")
    return client


def prompt_binding(harness: DshHarness, binding_id: str, text: str) -> JsonDict:
    return acp_client(harness).prompt(binding_id, text)


def cancel_binding(harness: DshHarness, binding_id: str) -> None:
    acp_client(harness).cancel(binding_id)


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
