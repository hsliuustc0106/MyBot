"""Scripted HarnessPort used by S2 contract tests."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from typing import Literal

from harness.api import (
    HarnessInvalid,
    HarnessNotFound,
    HarnessPort,
    TurnCancelled,
    TurnChunk,
    TurnCompleted,
    TurnEvent,
    TurnFailed,
    TurnInterrupted,
)

ScriptName = Literal[
    "reply",
    "stall",
    "cancel_latency",
    "fail",
    "crash_mid_turn",
    "complete_but_not_durable",
    "late_chunks_after_cancel",
    "persist_fail",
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
    ) -> None:
        if script not in SCRIPTS:
            raise HarnessInvalid(f"unknown script {script}")
        self.script = script
        self.reply_text = reply_text
        self.cancel_delay_s = cancel_delay_s
        self.chunk_size = max(1, chunk_size)
        self._bindings: dict[str, str] = {}
        self._closed: set[str] = set()
        self._durable: dict[str, bool] = {}
        self._cancel = threading.Event()
        self._active_run: str | None = None
        self._lock = threading.Lock()
        self.prompts: list[str] = []
        self.started = False

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.started = False

    def open_session(self, session_id: str) -> str:
        binding_id = f"fake-{session_id}"
        self._bindings[session_id] = binding_id
        self._closed.discard(session_id)
        self._durable[session_id] = True
        return binding_id

    def resume_session(self, session_id: str, binding_id: str) -> None:
        current = self._bindings.get(session_id)
        if current is None:
            raise HarnessNotFound()
        if current != binding_id:
            raise HarnessInvalid("binding mismatch")
        if session_id in self._closed:
            raise HarnessNotFound("session is closed")
        if not self._durable.get(session_id, False):
            raise HarnessNotFound("binding is not durable")

    def close_session(self, session_id: str) -> None:
        if session_id not in self._bindings:
            raise HarnessNotFound()
        self._closed.add(session_id)

    def delete_session(self, session_id: str) -> None:
        if session_id not in self._bindings:
            raise HarnessNotFound()
        if session_id not in self._closed:
            raise HarnessInvalid("session must be closed before deletion")
        self._bindings.pop(session_id, None)
        self._durable.pop(session_id, None)
        self._closed.discard(session_id)

    def start_turn(self, session_id: str, run_id: str, text: str) -> Iterator[TurnEvent]:
        if session_id not in self._bindings or session_id in self._closed:
            raise HarnessNotFound()
        self.prompts.append(text)
        with self._lock:
            self._cancel.clear()
            self._active_run = run_id
        try:
            yield from self._run_script(session_id, run_id)
        finally:
            with self._lock:
                if self._active_run == run_id:
                    self._active_run = None

    def cancel_turn(self, session_id: str, run_id: str) -> None:
        del session_id
        with self._lock:
            if self._active_run != run_id:
                return
            self._cancel.set()

    def binding_is_durable(self, session_id: str) -> bool:
        return self._durable.get(session_id, False)

    def _run_script(self, session_id: str, run_id: str) -> Iterator[TurnEvent]:
        if self.script == "reply":
            yield from self._emit_reply(run_id, complete=True)
            return
        if self.script == "stall":
            yield TurnChunk(run_id=run_id, seq=1, delta="...")
            self._cancel.wait()
            yield TurnCancelled(run_id=run_id)
            return
        if self.script == "cancel_latency":
            yield TurnChunk(run_id=run_id, seq=1, delta="working")
            self._cancel.wait()
            time.sleep(self.cancel_delay_s)
            yield TurnCancelled(run_id=run_id)
            return
        if self.script == "fail":
            yield TurnChunk(run_id=run_id, seq=1, delta="x")
            yield TurnFailed(run_id=run_id, code="UNAVAILABLE", message="scripted failure")
            return
        if self.script == "crash_mid_turn":
            yield TurnChunk(run_id=run_id, seq=1, delta="par")
            yield TurnInterrupted(run_id=run_id, reason="crash_mid_turn")
            return
        if self.script == "complete_but_not_durable":
            yield from self._emit_reply(run_id, complete=True)
            self._durable[session_id] = False
            return
        if self.script == "persist_fail":
            yield TurnChunk(run_id=run_id, seq=1, delta="partial")
            yield TurnInterrupted(run_id=run_id, reason="persist_fail")
            return
        yield from self._late_chunks(run_id)

    def _emit_reply(self, run_id: str, *, complete: bool) -> Iterator[TurnEvent]:
        assembled = ""
        chunks = range(0, len(self.reply_text), self.chunk_size)
        for seq, index in enumerate(chunks, start=1):
            if self._cancel.is_set():
                yield TurnCancelled(run_id=run_id)
                return
            delta = self.reply_text[index : index + self.chunk_size]
            assembled += delta
            yield TurnChunk(run_id=run_id, seq=seq, delta=delta)
        if complete:
            yield TurnCompleted(run_id=run_id, text=assembled)

    def _late_chunks(self, run_id: str) -> Iterator[TurnEvent]:
        yield TurnChunk(run_id=run_id, seq=1, delta="vis")
        self._cancel.wait()
        yield TurnChunk(run_id=run_id, seq=2, delta="ible-late")
        yield TurnCancelled(run_id=run_id)


def as_port(fake: FakeHarness) -> HarnessPort:
    return fake
