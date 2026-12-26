"""Public harness port: turn events, controlled errors, and HarnessPort."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

HarnessErrorCode = Literal[
    "UNAVAILABLE",
    "SESSION_ALREADY_OWNED",
    "NOT_FOUND",
    "INVALID",
    "INTERRUPTED",
]


class HarnessError(Exception):
    """Controlled harness failure. Callers branch on ``code``, never on DSH text."""

    def __init__(self, code: HarnessErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class HarnessUnavailable(HarnessError):
    def __init__(self, message: str = "harness unavailable") -> None:
        super().__init__("UNAVAILABLE", message)


class HarnessSessionOwned(HarnessError):
    def __init__(self, message: str = "session already owned") -> None:
        super().__init__("SESSION_ALREADY_OWNED", message)


class HarnessNotFound(HarnessError):
    def __init__(self, message: str = "harness session not found") -> None:
        super().__init__("NOT_FOUND", message)


class HarnessInvalid(HarnessError):
    def __init__(self, message: str = "invalid harness request") -> None:
        super().__init__("INVALID", message)


@dataclass(frozen=True)
class TurnChunk:
    run_id: str
    seq: int
    delta: str


@dataclass(frozen=True)
class TurnCompleted:
    run_id: str
    text: str


@dataclass(frozen=True)
class TurnFailed:
    run_id: str
    code: str
    message: str


@dataclass(frozen=True)
class TurnCancelled:
    run_id: str


@dataclass(frozen=True)
class TurnInterrupted:
    run_id: str
    reason: str


TurnEvent = TurnChunk | TurnCompleted | TurnFailed | TurnCancelled | TurnInterrupted

TERMINAL_EVENT_TYPES = (TurnCompleted, TurnFailed, TurnCancelled, TurnInterrupted)


def is_terminal_event(event: TurnEvent) -> bool:
    return isinstance(event, TERMINAL_EVENT_TYPES)


@runtime_checkable
class HarnessPort(Protocol):
    """Synchronous turn port used by Session Manager in later PRs."""

    def open_session(self, session_id: str) -> str:
        """Bind ``session_id`` and return the harness binding id."""
        ...

    def resume_session(self, session_id: str, binding_id: str) -> None:
        """Resume a previously opened binding."""
        ...

    def close_session(self, session_id: str) -> None:
        """Release the binding for ``session_id``."""
        ...

    def delete_session(self, session_id: str) -> None:
        """Delete a closed session binding. Resume after this must fail."""
        ...

    def start_turn(self, session_id: str, run_id: str, text: str) -> Iterator[TurnEvent]:
        """Run one user turn and yield chunks followed by exactly one terminal event."""
        ...

    def cancel_turn(self, session_id: str, run_id: str) -> None:
        """Request cancellation of the active turn."""
        ...

    def binding_is_durable(self, session_id: str) -> bool:
        """Return whether the current binding would survive a process crash."""
        ...
