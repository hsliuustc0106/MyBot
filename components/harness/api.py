"""Public harness port: turn events, controlled errors, and HarnessPort."""

from __future__ import annotations

import threading
import time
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

    def adopt_binding(self, session_id: str, binding_id: str) -> None:
        """Point the session mapping at a still-live binding."""
        ...

    def close_session(self, session_id: str) -> None:
        """Release the binding for ``session_id``."""
        ...

    def delete_session(self, session_id: str) -> None:
        """Delete a closed session binding. Resume after this must fail."""
        ...

    def close_binding(self, binding_id: str) -> None:
        """Release one binding without requiring it to be the current mapping."""
        ...

    def delete_binding(self, binding_id: str) -> None:
        """Delete a closed binding. Resume after this must fail."""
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

    def list_bindings(self) -> list[str]:
        """Return harness binding ids still known to this process or disk."""
        ...


ScriptName = Literal[
    "reply",
    "stall",
    "cancel_latency",
    "fail",
    "crash_mid_turn",
    "complete_but_not_durable",
    "late_chunks_after_cancel",
    "persist_fail",
    "slow_reply",
]

SCRIPTS: tuple[ScriptName, ...] = (
    "reply",
    "stall",
    "cancel_latency",
    "fail",
    "crash_mid_turn",
    "complete_but_not_durable",
    "late_chunks_after_cancel",
    "persist_fail",
    "slow_reply",
)


class FakeHarness:
    """In-process harness whose turn behaviour is selected by ``script``."""

    def __init__(
        self,
        script: ScriptName = "reply",
        *,
        reply_text: str = "hello from fake",
        cancel_delay_s: float = 0.05,
        chunk_size: int = 4,
        slow_delay_s: float = 0.12,
    ) -> None:
        if script not in SCRIPTS:
            raise HarnessInvalid(f"unknown script {script}")
        self.script = script
        self.reply_text = reply_text
        self.cancel_delay_s = cancel_delay_s
        self.chunk_size = max(1, chunk_size)
        self.slow_delay_s = slow_delay_s
        self._bindings: dict[str, str] = {}
        self._owners: dict[str, str] = {}
        self._closed: set[str] = set()
        self._closed_bindings: set[str] = set()
        self._open_counts: dict[str, int] = {}
        self._durable: dict[str, bool] = {}
        self._cancels: dict[str, threading.Event] = {}
        self._active_runs: dict[str, str] = {}
        self._lock = threading.Lock()
        self.prompts: list[str] = []
        self.started = False
        self.session_scripts: dict[str, ScriptName] = {}
        self.session_reply_texts: dict[str, str] = {}

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.started = False

    def open_session(self, session_id: str) -> str:
        count = self._open_counts.get(session_id, 0) + 1
        self._open_counts[session_id] = count
        binding_id = f"fake-{session_id}" if count == 1 else f"fake-{session_id}-{count}"
        self._bindings[session_id] = binding_id
        self._owners[binding_id] = session_id
        self._closed.discard(session_id)
        self._closed_bindings.discard(binding_id)
        self._durable[session_id] = True
        return binding_id

    def resume_session(self, session_id: str, binding_id: str) -> None:
        current = self._bindings.get(session_id)
        if current is not None and current != binding_id:
            raise HarnessInvalid("binding mismatch")
        self.adopt_binding(session_id, binding_id)

    def adopt_binding(self, session_id: str, binding_id: str) -> None:
        owner = self._owners.get(binding_id)
        if owner is None:
            raise HarnessNotFound()
        if owner != session_id:
            raise HarnessInvalid("binding mismatch")
        if binding_id in self._closed_bindings:
            raise HarnessNotFound("session is closed")
        if not self._durable.get(session_id, False):
            raise HarnessNotFound("binding is not durable")
        self._bindings[session_id] = binding_id
        self._closed.discard(session_id)

    def close_session(self, session_id: str) -> None:
        binding_id = self._bindings.get(session_id)
        if binding_id is None:
            raise HarnessNotFound()
        self.close_binding(binding_id)

    def delete_session(self, session_id: str) -> None:
        binding_id = self._bindings.get(session_id)
        if binding_id is None:
            raise HarnessNotFound()
        self.delete_binding(binding_id)

    def close_binding(self, binding_id: str) -> None:
        session_id = self._owners.get(binding_id)
        if session_id is None:
            raise HarnessNotFound()
        self._closed_bindings.add(binding_id)
        if self._bindings.get(session_id) == binding_id:
            self._closed.add(session_id)

    def delete_binding(self, binding_id: str) -> None:
        session_id = self._owners.get(binding_id)
        if session_id is None:
            raise HarnessNotFound()
        current = self._bindings.get(session_id)
        if current == binding_id and binding_id not in self._closed_bindings:
            raise HarnessInvalid("session must be closed before deletion")
        self._owners.pop(binding_id, None)
        self._closed_bindings.discard(binding_id)
        if self._bindings.get(session_id) == binding_id:
            self._bindings.pop(session_id, None)
            self._closed.discard(session_id)
        if session_id not in self._owners.values():
            self._durable.pop(session_id, None)

    def start_turn(self, session_id: str, run_id: str, text: str) -> Iterator[TurnEvent]:
        if session_id not in self._bindings or session_id in self._closed:
            raise HarnessNotFound()
        with self._lock:
            self.prompts.append(text)
            cancel = self._cancels.setdefault(run_id, threading.Event())
            self._active_runs[session_id] = run_id
        try:
            yield from self._run_script(session_id, run_id, cancel)
        finally:
            with self._lock:
                if self._active_runs.get(session_id) == run_id:
                    del self._active_runs[session_id]

    def cancel_turn(self, session_id: str, run_id: str) -> None:
        with self._lock:
            active = self._active_runs.get(session_id)
            if active is not None and active != run_id:
                return
            cancel = self._cancels.setdefault(run_id, threading.Event())
            cancel.set()

    def binding_is_durable(self, session_id: str) -> bool:
        return self._durable.get(session_id, False)

    def list_bindings(self) -> list[str]:
        return list(self._owners)

    def _run_script(
        self,
        session_id: str,
        run_id: str,
        cancel: threading.Event,
    ) -> Iterator[TurnEvent]:
        script = self.session_scripts.get(session_id, self.script)
        reply_text = self.session_reply_texts.get(session_id, self.reply_text)
        if script == "reply":
            yield from self._emit_reply(run_id, cancel, complete=True, reply_text=reply_text)
            return
        if script == "slow_reply":
            yield from self._emit_reply(
                run_id, cancel, complete=True, delay_s=self.slow_delay_s, reply_text=reply_text
            )
            return
        if script == "stall":
            yield TurnChunk(run_id=run_id, seq=1, delta="...")
            cancel.wait()
            yield TurnCancelled(run_id=run_id)
            return
        if script == "cancel_latency":
            yield TurnChunk(run_id=run_id, seq=1, delta="working")
            cancel.wait()
            time.sleep(self.cancel_delay_s)
            yield TurnCancelled(run_id=run_id)
            return
        if script == "fail":
            yield TurnChunk(run_id=run_id, seq=1, delta="x")
            yield TurnFailed(run_id=run_id, code="UNAVAILABLE", message="scripted failure")
            return
        if script == "crash_mid_turn":
            yield TurnChunk(run_id=run_id, seq=1, delta="par")
            yield TurnInterrupted(run_id=run_id, reason="crash_mid_turn")
            return
        if script == "complete_but_not_durable":
            yield from self._emit_reply(run_id, cancel, complete=True, reply_text=reply_text)
            self._durable[session_id] = False
            return
        if script == "persist_fail":
            yield TurnChunk(run_id=run_id, seq=1, delta="partial")
            yield TurnInterrupted(run_id=run_id, reason="persist_fail")
            return
        yield from self._late_chunks(run_id, cancel)

    def _emit_reply(
        self,
        run_id: str,
        cancel: threading.Event,
        *,
        complete: bool,
        delay_s: float = 0.0,
        reply_text: str | None = None,
    ) -> Iterator[TurnEvent]:
        text = self.reply_text if reply_text is None else reply_text
        assembled = ""
        chunks = range(0, len(text), self.chunk_size)
        for seq, index in enumerate(chunks, start=1):
            if delay_s > 0:
                cancel.wait(delay_s)
            if cancel.is_set():
                yield TurnCancelled(run_id=run_id)
                return
            delta = text[index : index + self.chunk_size]
            assembled += delta
            yield TurnChunk(run_id=run_id, seq=seq, delta=delta)
        if complete:
            yield TurnCompleted(run_id=run_id, text=assembled)

    def _late_chunks(self, run_id: str, cancel: threading.Event) -> Iterator[TurnEvent]:
        yield TurnChunk(run_id=run_id, seq=1, delta="vis")
        cancel.wait()
        yield TurnChunk(run_id=run_id, seq=2, delta="ible-late")
        yield TurnCancelled(run_id=run_id)


def as_port(fake: FakeHarness) -> HarnessPort:
    return fake
