"""HarnessPort types reject illegal terminal shapes and stay exhaustive."""

from __future__ import annotations

from collections.abc import Iterator

from harness.api import (
    HarnessError,
    HarnessPort,
    HarnessSessionOwned,
    HarnessUnavailable,
    TurnCancelled,
    TurnChunk,
    TurnCompleted,
    TurnEvent,
    TurnFailed,
    TurnInterrupted,
    is_terminal_event,
)


class _StubHarness:
    def open_session(self, session_id: str) -> str:
        return f"bind-{session_id}"

    def resume_session(self, session_id: str, binding_id: str) -> None:
        del session_id, binding_id

    def adopt_binding(self, session_id: str, binding_id: str) -> None:
        del session_id, binding_id

    def close_session(self, session_id: str) -> None:
        del session_id

    def delete_session(self, session_id: str) -> None:
        del session_id

    def close_binding(self, binding_id: str) -> None:
        del binding_id

    def delete_binding(self, binding_id: str) -> None:
        del binding_id

    def start_turn(self, session_id: str, run_id: str, text: str) -> Iterator[TurnEvent]:
        del session_id, text
        yield TurnChunk(run_id=run_id, seq=1, delta="hi")
        yield TurnCompleted(run_id=run_id, text="hi")

    def cancel_turn(self, session_id: str, run_id: str) -> None:
        del session_id, run_id

    def binding_is_durable(self, session_id: str) -> bool:
        del session_id
        return True

    def list_bindings(self) -> list[str]:
        return []


def test_stub_satisfies_harness_port() -> None:
    port: HarnessPort = _StubHarness()
    assert isinstance(port, HarnessPort)
    assert port.open_session("sess-1") == "bind-sess-1"
    events = list(port.start_turn("sess-1", "run-1", "hello"))
    assert events[0] == TurnChunk(run_id="run-1", seq=1, delta="hi")
    assert events[1] == TurnCompleted(run_id="run-1", text="hi")
    assert is_terminal_event(events[1])
    assert not is_terminal_event(events[0])


def test_terminal_union_covers_every_outcome() -> None:
    terminals: tuple[TurnEvent, ...] = (
        TurnCompleted(run_id="run-1", text="done"),
        TurnFailed(run_id="run-1", code="UNAVAILABLE", message="boom"),
        TurnCancelled(run_id="run-1"),
        TurnInterrupted(run_id="run-1", reason="crash"),
    )
    assert all(is_terminal_event(event) for event in terminals)


def test_controlled_errors_expose_stable_codes() -> None:
    unavailable = HarnessUnavailable()
    owned = HarnessSessionOwned()
    assert isinstance(unavailable, HarnessError)
    assert unavailable.code == "UNAVAILABLE"
    assert owned.code == "SESSION_ALREADY_OWNED"
    assert "dsh" not in owned.message.lower()
