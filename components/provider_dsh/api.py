"""Public DSH HarnessPort implementation."""

from __future__ import annotations

import os
import signal
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from harness.api import (
    HarnessInvalid,
    HarnessNotFound,
    HarnessSessionOwned,
    HarnessUnavailable,
    TurnCancelled,
    TurnChunk,
    TurnCompleted,
    TurnEvent,
    TurnFailed,
    TurnInterrupted,
)
from provider_dsh.acp import AcpClient, build_child_env
from provider_dsh.home import (
    delete_closed_session,
    find_session_dir,
    list_session_binding_ids,
    prepare_dsh_home,
)
from provider_dsh.jsonutil import JsonDict, as_json_dict
from provider_dsh.profile import write_profile_patch
from provider_dsh.setup_dsh import ensure_runtime, resolve_node
from provider_dsh.verify import require_patched_runtime

__all__ = [
    "DshHarness",
    "build_child_env",
    "ensure_runtime",
    "find_session_dir",
]


@dataclass
class _TurnSlot:
    run_id: str
    session_id: str
    binding_id: str
    chunks: list[str] = field(default_factory=lambda: [])
    seq: int = 0
    prompt_done: threading.Event = field(default_factory=threading.Event)
    update_event: threading.Event = field(default_factory=threading.Event)
    prompt_result: JsonDict | None = None
    prompt_error: Exception | None = None
    cancel_requested: bool = False
    cancel_returned: bool = False
    late_updates_after_cancel: int = 0


class DshHarness:
    """Drive ``dsh --profile acp`` and map ACP traffic onto HarnessPort events."""

    def __init__(
        self,
        *,
        dsh_home: Path,
        workspace: Path,
        llm_base_url: str,
        api_key: str = "dummy-dsh-key",
        mcp_servers_for: Callable[[str], list[JsonDict]] | None = None,
        on_session_end: Callable[[str], None] | None = None,
    ) -> None:
        self.dsh_home = dsh_home
        self.workspace = workspace
        self.llm_base_url = llm_base_url
        self.api_key = api_key
        self._mcp_servers_for = mcp_servers_for
        self._on_session_end = on_session_end
        self._client: AcpClient | None = None
        self._bindings: dict[str, str] = {}
        self._binding_sessions: dict[str, str] = {}
        self._cwds: dict[str, Path] = {}
        self._closed: set[str] = set()
        self._closed_bindings: set[str] = set()
        self._live_bindings: set[str] = set()
        self._durable: dict[str, bool] = {}
        self._turns: dict[str, _TurnSlot] = {}
        self._cancelled_bindings: set[str] = set()
        self._updates: list[JsonDict] = []
        self._disconnected = threading.Event()
        self._late_updates_after_cancel = 0
        self._state_lock = threading.Lock()

    def start(self) -> None:
        require_patched_runtime()
        prepare_dsh_home(self.dsh_home)
        self.workspace.mkdir(parents=True, exist_ok=True)
        write_profile_patch(self.dsh_home, llm_base_url=self.llm_base_url)
        self._disconnected.clear()
        self._client = AcpClient(
            dsh_home=self.dsh_home,
            workspace=self.workspace,
            llm_base_url=self.llm_base_url,
            api_key=self.api_key,
            node=resolve_node(),
            on_update=self._on_update,
            on_disconnect=self._on_disconnect,
        )
        try:
            self._client.initialize()
        except Exception as exc:
            self.stop()
            raise HarnessUnavailable("dsh failed to initialize") from exc

    def stop(self) -> None:
        client = self._client
        self._client = None
        if client is not None:
            client.terminate()

    def kill(self) -> None:
        client = self._client
        self._client = None
        self._disconnected.set()
        if client is not None:
            client.kill()
        with self._state_lock:
            slots = list(self._turns.values())
        for slot in slots:
            slot.prompt_done.set()
            slot.update_event.set()

    def freeze(self) -> None:
        client = self._require_client()
        os.kill(client.pid, signal.SIGSTOP)

    @property
    def pid(self) -> int:
        return self._require_client().pid

    def open_session(self, session_id: str) -> str:
        client = self._require_client()
        binding_id = client.new_session(self.workspace, self._mcp_servers(session_id))
        self._bindings[session_id] = binding_id
        self._binding_sessions[binding_id] = session_id
        self._live_bindings.add(binding_id)
        self._cwds[session_id] = self.workspace
        self._closed.discard(session_id)
        self._durable[session_id] = True
        return binding_id

    def resume_session(self, session_id: str, binding_id: str) -> None:
        current = self._bindings.get(session_id)
        if (
            binding_id not in self._live_bindings
            and find_session_dir(self.dsh_home, binding_id) is None
        ):
            raise HarnessNotFound()
        if current is not None and current != binding_id:
            raise HarnessInvalid("binding mismatch")
        self.adopt_binding(session_id, binding_id)

    def adopt_binding(self, session_id: str, binding_id: str) -> None:
        live = binding_id in self._live_bindings
        on_disk = find_session_dir(self.dsh_home, binding_id) is not None
        if not live and not on_disk:
            raise HarnessNotFound()
        owner = self._binding_sessions.get(binding_id)
        if owner is not None and owner != session_id:
            raise HarnessInvalid("binding mismatch")
        if binding_id in self._closed_bindings:
            raise HarnessNotFound("session is closed")
        if session_id in self._durable and not self._durable[session_id]:
            raise HarnessNotFound("binding is not durable")
        cwd = self._cwds.get(session_id, self.workspace)
        if not live:
            client = self._require_client()
            client.resume_session(binding_id, cwd, self._mcp_servers(session_id))
            self._live_bindings.add(binding_id)
        self._bindings[session_id] = binding_id
        self._binding_sessions[binding_id] = session_id
        self._cwds[session_id] = cwd
        self._closed.discard(session_id)
        self._closed_bindings.discard(binding_id)
        self._durable[session_id] = True

    def close_session(self, session_id: str) -> None:
        binding_id = self._bindings.get(session_id)
        if binding_id is None:
            raise HarnessNotFound()
        self.close_binding(binding_id)

    def close_binding(self, binding_id: str) -> None:
        client = self._require_client()
        client.close_session(binding_id)
        self._closed_bindings.add(binding_id)
        self._live_bindings.discard(binding_id)
        for session_id, current in self._bindings.items():
            if current != binding_id:
                continue
            self._closed.add(session_id)
            if self._on_session_end is not None:
                self._on_session_end(session_id)
            break

    def list_bindings(self) -> list[str]:
        found = set(self._live_bindings)
        found.update(self._binding_sessions)
        found.update(list_session_binding_ids(self.dsh_home))
        return sorted(found)

    def delete_session(self, session_id: str) -> None:
        binding_id = self._bindings.get(session_id)
        if binding_id is None:
            raise HarnessNotFound()
        self.delete_binding(binding_id)

    def delete_binding(self, binding_id: str) -> None:
        current_ids = [
            session_id for session_id, current in self._bindings.items() if current == binding_id
        ]
        if current_ids and binding_id not in self._closed_bindings:
            raise HarnessInvalid("session must be closed before deletion")
        try:
            delete_closed_session(self.dsh_home, binding_id)
        except HarnessSessionOwned:
            if current_ids:
                raise
            self._require_client().close_session(binding_id)
            self._closed_bindings.add(binding_id)
            delete_closed_session(self.dsh_home, binding_id)
        self._closed_bindings.discard(binding_id)
        self._live_bindings.discard(binding_id)
        self._binding_sessions.pop(binding_id, None)
        for session_id, current in list(self._bindings.items()):
            if current != binding_id:
                continue
            self._bindings.pop(session_id, None)
            self._durable.pop(session_id, None)
            self._closed.discard(session_id)
            if self._on_session_end is not None:
                self._on_session_end(session_id)
            break

    def start_turn(self, session_id: str, run_id: str, text: str) -> Iterator[TurnEvent]:
        binding_id = self._bindings.get(session_id)
        if binding_id is None:
            raise HarnessNotFound()
        client = self._require_client()
        slot = _TurnSlot(run_id=run_id, session_id=session_id, binding_id=binding_id)
        with self._state_lock:
            if session_id in self._turns:
                raise HarnessInvalid("session already has an active turn")
            self._turns[session_id] = slot
            self._cancelled_bindings.discard(binding_id)
            self._late_updates_after_cancel = 0
        self._disconnected.clear()

        def _run_prompt() -> None:
            try:
                result = client.prompt(binding_id, text)
                with self._state_lock:
                    slot.prompt_result = result
            except Exception as exc:
                with self._state_lock:
                    slot.prompt_error = exc
            finally:
                slot.prompt_done.set()
                slot.update_event.set()

        worker = threading.Thread(target=_run_prompt, name=f"dsh-prompt-{run_id}", daemon=True)
        worker.start()
        emitted = 0
        try:
            while True:
                slot.update_event.wait(0.05)
                slot.update_event.clear()
                with self._state_lock:
                    pending = list(slot.chunks[emitted:])
                for delta in pending:
                    emitted += 1
                    slot.seq += 1
                    yield TurnChunk(run_id=run_id, seq=slot.seq, delta=delta)
                if self._disconnected.is_set() and not slot.prompt_done.is_set():
                    yield TurnInterrupted(run_id=run_id, reason="dsh disconnected")
                    return
                if slot.prompt_done.is_set():
                    with self._state_lock:
                        pending = list(slot.chunks[emitted:])
                    for delta in pending:
                        emitted += 1
                        slot.seq += 1
                        yield TurnChunk(run_id=run_id, seq=slot.seq, delta=delta)
                    yield self._terminal_event(slot)
                    return
        finally:
            with self._state_lock:
                current = self._turns.get(session_id)
                if current is slot:
                    del self._turns[session_id]

    def cancel_turn(self, session_id: str, run_id: str) -> None:
        binding_id = self._bindings.get(session_id)
        if binding_id is None:
            raise HarnessNotFound()
        with self._state_lock:
            slot = self._turns.get(session_id)
            if slot is None or slot.run_id != run_id:
                return
            slot.cancel_requested = True
        self._require_client().cancel(binding_id)
        with self._state_lock:
            slot = self._turns.get(session_id)
            if slot is not None and slot.run_id == run_id:
                slot.cancel_returned = True
                self._cancelled_bindings.add(binding_id)

    def binding_is_durable(self, session_id: str) -> bool:
        return self._durable.get(session_id, False)

    def recorded_updates(self) -> tuple[JsonDict, ...]:
        with self._state_lock:
            return tuple(self._updates)

    def late_updates_after_cancel(self) -> int:
        with self._state_lock:
            return self._late_updates_after_cancel

    def _terminal_event(self, slot: _TurnSlot) -> TurnEvent:
        run_id = slot.run_id
        if self._disconnected.is_set() or (
            self._client is None or self._client.proc.poll() is not None
        ):
            return TurnInterrupted(run_id=run_id, reason="dsh disconnected")
        with self._state_lock:
            prompt_error = slot.prompt_error
            result = slot.prompt_result or {}
            text = "".join(slot.chunks)
            has_chunks = bool(slot.chunks)
        if prompt_error is not None:
            if has_chunks:
                return TurnInterrupted(run_id=run_id, reason="prompt failed after stream")
            return TurnFailed(run_id=run_id, code="UNAVAILABLE", message="turn failed")
        stop = result.get("stopReason")
        if stop == "cancelled":
            return TurnCancelled(run_id=run_id)
        if stop in {"end_turn", "max_tokens", None}:
            self._durable[slot.session_id] = True
            return TurnCompleted(run_id=run_id, text=text)
        return TurnFailed(run_id=run_id, code="UNAVAILABLE", message="turn failed")

    def _on_update(self, params: JsonDict) -> None:
        binding_id = params.get("sessionId")
        session_id = None
        if isinstance(binding_id, str):
            session_id = self._binding_sessions.get(binding_id)
        with self._state_lock:
            self._updates.append(params)
            slot = None if session_id is None else self._turns.get(session_id)
            cancelled = isinstance(binding_id, str) and binding_id in self._cancelled_bindings
            if cancelled or (slot is not None and slot.cancel_returned):
                if slot is not None:
                    slot.late_updates_after_cancel += 1
                self._late_updates_after_cancel += 1
            typed_update = as_json_dict(params.get("update"))
            if (
                slot is not None
                and typed_update is not None
                and typed_update.get("sessionUpdate") == "agent_message_chunk"
            ):
                typed_content = as_json_dict(typed_update.get("content"))
                if typed_content is not None:
                    text = typed_content.get("text")
                    if isinstance(text, str) and text:
                        slot.chunks.append(text)
                        slot.update_event.set()
                        return
            if slot is not None:
                slot.update_event.set()

    def _on_disconnect(self) -> None:
        self._disconnected.set()
        with self._state_lock:
            slots = list(self._turns.values())
        for slot in slots:
            slot.update_event.set()
            slot.prompt_done.set()

    def _mcp_servers(self, session_id: str) -> list[JsonDict] | None:
        if self._mcp_servers_for is None:
            return None
        return self._mcp_servers_for(session_id)

    def _require_client(self) -> AcpClient:
        if self._client is None:
            raise HarnessUnavailable("dsh is not running")
        return self._client
