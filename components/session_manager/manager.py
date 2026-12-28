"""Run lifecycle orchestration over ControlStore and HarnessPort."""

from __future__ import annotations

import contextlib
import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from control_store.api import (
    AcceptQueueResult,
    AcceptSendResult,
    ControlStore,
    ControlStoreBusy,
    ControlStoreConflict,
    ControlStoreError,
    ControlStoreNotFound,
    HistoryClearResult,
    MessageRecord,
    OperationRecord,
    QueueItemRecord,
    RecoverResult,
    RequestStopResult,
    SessionMutationResult,
    SessionRecord,
    TerminalOutcome,
    payload_exceeds_limit,
)
from harness.api import (
    HarnessError,
    HarnessInvalid,
    HarnessNotFound,
    HarnessPort,
    HarnessSessionOwned,
    HarnessUnavailable,
    TurnCancelled,
    TurnChunk,
    TurnCompleted,
    TurnEvent,
    TurnFailed,
)
from host_mcp.api import (
    ApprovalConflict,
    ApprovalNotFound,
    ApprovalRejected,
    ApprovalRequest,
    HostMcpServer,
    NoteUndoConflict,
    NoteUndoNotFound,
    NoteWrite,
    ToolProgress,
)

DEFAULT_SESSION_ID = "sess-1"
CANCEL_NOTICE = "上一轮已被用户取消，其部分输出未向用户展示"
RECOVERY_NOTICE = "上一轮运行结果未知，上下文可能不完整"
INTERNAL_ERROR_MESSAGE = "internal error"
LOGGER = logging.getLogger("session_manager")
EventListener = Callable[["SessionEvent"], None]


def client_error_message(message: str | None, fallback: str = "harness failed") -> str:
    if message is None or message == "":
        return fallback
    return message


@dataclass(frozen=True)
class SessionEvent:
    event: str
    params: dict[str, object]


@dataclass(frozen=True)
class StateSnapshot:
    session_id: str
    state: str
    active_run: dict[str, object] | None
    last_message_id: str | None


@dataclass
class _ActiveTurn:
    session_id: str
    run_id: str
    operation_id: str
    text: str
    last_seq: int = 0
    draft_text: str = ""
    drop_chunks: bool = False
    terminal_emitted: bool = False
    committed_status: str | None = None
    committed_message_id: str | None = None
    thread: threading.Thread | None = None
    done: threading.Event = field(default_factory=threading.Event)


class SessionManager:
    """Own one in-flight turn per session and publish CHAT-C1-shaped events."""

    def __init__(
        self,
        store: ControlStore,
        harness: HarnessPort,
        *,
        default_session_id: str = DEFAULT_SESSION_ID,
        before_commit: Callable[[object], None] | None = None,
        host_mcp: HostMcpServer | None = None,
    ) -> None:
        self._store = store
        self._harness = harness
        self._default_session_id = default_session_id
        self._before_commit = before_commit
        self._host_mcp = host_mcp
        self._lock = threading.Lock()
        self._closed = False
        self._listeners: list[EventListener] = []
        self._active: dict[str, _ActiveTurn] = {}
        self._opened_sessions: set[str] = set()
        self._orphan_bindings: set[str] = set()
        self._creating_bindings: set[str] = set()
        self._session_locks: dict[str, threading.RLock] = {}
        if host_mcp is not None:
            host_mcp.subscribe_approval(self._on_approval_requested)
            host_mcp.subscribe_progress(self._on_tool_progress)
            host_mcp.subscribe_note_written(self._on_note_written)

    @property
    def harness(self) -> HarnessPort:
        return self._harness

    @property
    def store(self) -> ControlStore:
        return self._store

    def start(self, *, recover: bool = True) -> RecoverResult:
        recovered = (
            self._store.startup_recover()
            if recover
            else RecoverResult(unknown_run_ids=(), resumed_clears=())
        )
        if self._host_mcp is not None:
            self._host_mcp.mark_session_unknown(self._default_session_id)
        self._store.ensure_session(self._default_session_id)
        self._ensure_harness_session(self._default_session_id)
        self._discover_unreferenced_bindings()
        self._reclaim_orphan_bindings()
        self._drain_all_queues()
        return recovered

    def close(self) -> None:
        with self._lock:
            self._closed = True
            active_turns = list(self._active.values())
            for active in active_turns:
                active.drop_chunks = True
        for active in active_turns:
            with contextlib.suppress(HarnessError):
                self._harness.cancel_turn(active.session_id, active.run_id)
            if active.thread is not None:
                active.thread.join(timeout=2)
        with self._lock:
            opened = list(self._opened_sessions)
            self._opened_sessions.clear()
        for session_id in opened:
            with self._session_lock(session_id):
                with contextlib.suppress(HarnessError):
                    self._harness.close_session(session_id)
                self._converge_session_tools(session_id, "cancelled")

    def subscribe(self, listener: EventListener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def open_session(self, session_id: str | None = None) -> str:
        resolved = session_id or self._default_session_id
        record = self._store.get_session(resolved)
        if record is not None and record.deleted:
            raise ControlStoreNotFound("unknown session")
        if record is None:
            self._store.ensure_session(resolved)
        self._ensure_harness_session(resolved)
        return resolved

    def list_messages(self, session_id: str) -> tuple[MessageRecord, ...]:
        return self._store.list_visible_messages(session_id)

    def send(self, session_id: str, operation_id: str, text: str) -> AcceptSendResult:
        submitted = self.submit(session_id, operation_id, text)
        if isinstance(submitted, AcceptQueueResult):
            raise ControlStoreError("INVALID", "queued send requires submit")
        return submitted

    def submit(
        self,
        session_id: str,
        operation_id: str,
        text: str,
        *,
        mode: str | None = None,
    ) -> AcceptSendResult | AcceptQueueResult:
        if payload_exceeds_limit(text) or text == "":
            raise ControlStoreError("INVALID", "message text exceeds byte limit")
        if mode not in {None, "queue", "interrupt"}:
            raise ControlStoreError("INVALID", "bad mode")
        self._require_live_session(session_id)
        with self._session_lock(session_id):
            existing = self._store.reconcile_operation(operation_id)
            if existing is not None and existing.kind == "message.send":
                queued = self._queued_replay(session_id, operation_id, text, mode)
                if queued is not None:
                    return queued
            busy = self._store.has_active_run(session_id)
            with self._lock:
                busy = busy or session_id in self._active
            if busy and mode == "queue":
                queued = self._store.enqueue_send(session_id, operation_id, text)
                if not queued.replayed:
                    self._emit_queue(session_id)
                return queued
            if busy and mode == "interrupt":
                self._stop_locked(session_id)
                if not self.wait_until_idle(timeout=5.0, session_id=session_id):
                    raise ControlStoreBusy()
            elif busy:
                raise ControlStoreBusy()
            accepted = self._store.accept_send(session_id, operation_id, text, mode=mode)
            if accepted.replayed:
                self._raise_if_failed_replay(accepted)
                return accepted
            self._launch_accepted(accepted, text)
            return accepted

    def _launch_accepted(self, accepted: AcceptSendResult, text: str) -> None:
        try:
            self._ensure_harness_session(accepted.session_id)
        except BaseException as exc:
            self._fail_unstarted_run(accepted.run_id, exc)
            raise
        turn = _ActiveTurn(
            session_id=accepted.session_id,
            run_id=accepted.run_id,
            operation_id=accepted.operation_id,
            text=text,
        )
        worker = threading.Thread(
            target=self._run_turn,
            args=(turn,),
            name=f"session-turn-{accepted.run_id}",
            daemon=True,
        )
        turn.thread = worker
        with self._lock:
            self._active[accepted.session_id] = turn
        worker.start()
        self._emit_status(accepted.session_id, "running")

    def _queued_replay(
        self,
        session_id: str,
        operation_id: str,
        text: str,
        mode: str | None,
    ) -> AcceptQueueResult | None:
        for item in self._store.list_queue(session_id):
            if item.operation_id != operation_id:
                continue
            if item.text != text or mode != "queue":
                raise ControlStoreConflict()
            return AcceptQueueResult(
                session_id=session_id,
                operation_id=operation_id,
                queue_id=item.queue_id,
                position=item.accepted_position,
                replayed=True,
            )
        record = self._store.reconcile_operation(operation_id)
        if record is None:
            return None
        if record.payload_text != text or record.session_id != session_id:
            raise ControlStoreConflict()
        return None

    def stop(self, session_id: str, run_id: str | None = None) -> RequestStopResult:
        with self._session_lock(session_id):
            return self._stop_locked(session_id, run_id)

    def _stop_locked(self, session_id: str, run_id: str | None = None) -> RequestStopResult:
        stopped = self._store.request_stop(session_id, run_id)
        if stopped.status == "idle" or stopped.run_id is None:
            return stopped
        with self._lock:
            active = self._active.get(session_id)
            if active is not None and active.run_id == stopped.run_id:
                active.drop_chunks = True
        with contextlib.suppress(HarnessError):
            self._harness.cancel_turn(session_id, stopped.run_id)
        if self._host_mcp is not None:
            self._host_mcp.cancel_session_invocations(session_id, status="cancelled")
        if active is not None and active.run_id == stopped.run_id:
            active.done.wait(timeout=2)
            self._commit_if_still_active(active, TerminalOutcome(status="cancelled"))
            self._emit_terminal_if_needed(active)
        return stopped

    def get_operation(self, session_id: str, operation_id: str) -> OperationRecord:
        record = self._store.reconcile_operation(operation_id)
        if record is None or record.session_id != session_id:
            raise ControlStoreNotFound("unknown operation")
        return record

    def sync_state(self, session_id: str) -> StateSnapshot:
        messages = self._store.list_visible_messages(session_id)
        last_message_id = messages[-1].id if messages else None
        with self._lock:
            active = self._active.get(session_id)
            if active is None:
                return StateSnapshot(
                    session_id=session_id,
                    state="idle",
                    active_run=None,
                    last_message_id=last_message_id,
                )
            return StateSnapshot(
                session_id=session_id,
                state="running",
                active_run={
                    "run_id": active.run_id,
                    "operation_id": active.operation_id,
                    "last_seq": active.last_seq,
                    "draft_text": active.draft_text,
                },
                last_message_id=last_message_id,
            )

    def clear_history(
        self,
        session_id: str,
        operation_id: str | None = None,
    ) -> HistoryClearResult:
        with self._session_lock(session_id):
            return self._clear_history_locked(session_id, operation_id)

    def _clear_history_locked(
        self,
        session_id: str,
        operation_id: str | None = None,
    ) -> HistoryClearResult:
        if self._store.has_active_run(session_id):
            raise ControlStoreBusy()
        if operation_id is not None:
            existing = self._store.reconcile_operation(operation_id)
            if existing is not None:
                if existing.kind != "history.clear" or existing.session_id != session_id:
                    raise ControlStoreConflict()
                if existing.status == "completed":
                    return HistoryClearResult(
                        session_id=session_id,
                        operation_id=operation_id,
                        cleared=True,
                    )
        old_row = self._store.get_harness_binding(session_id)
        old_binding = None if old_row is None else old_row.binding_id
        binding_id = self._open_creating_binding(session_id)
        try:
            result = self._store.history_clear_and_rebind(
                session_id,
                binding_id,
                operation_id,
                durable=self._harness.binding_is_durable(session_id),
            )
        except BaseException:
            self._finish_creating_binding(binding_id)
            self._discard_uncommitted_binding(session_id, binding_id, old_binding)
            raise
        self._finish_creating_binding(binding_id)
        self._converge_session_tools(session_id, "cancelled")
        with self._lock:
            self._opened_sessions.add(session_id)
        if old_binding is not None and old_binding != binding_id:
            try:
                self._harness.close_binding(old_binding)
            except HarnessError:
                LOGGER.exception("failed to close previous harness binding %s", old_binding)
            try:
                self._harness.delete_binding(old_binding)
            except HarnessError:
                LOGGER.exception("failed to delete previous harness binding %s", old_binding)
                with self._lock:
                    self._orphan_bindings.add(old_binding)
        return result

    def _discard_uncommitted_binding(
        self,
        session_id: str,
        new_binding: str,
        old_binding: str | None,
    ) -> None:
        closed = False
        deleted = False
        try:
            self._harness.close_binding(new_binding)
            closed = True
        except HarnessNotFound:
            LOGGER.exception(
                "uncommitted harness binding %s already missing on close",
                new_binding,
            )
            closed = True
        except HarnessError:
            LOGGER.exception("failed to close uncommitted harness binding %s", new_binding)
        try:
            self._harness.delete_binding(new_binding)
            deleted = True
        except HarnessNotFound:
            LOGGER.exception(
                "uncommitted harness binding %s already missing on delete",
                new_binding,
            )
            deleted = True
        except HarnessError:
            LOGGER.exception("failed to delete uncommitted harness binding %s", new_binding)
        if not closed and not deleted:
            LOGGER.error(
                "orphan harness binding %s left after close and delete failed",
                new_binding,
            )
            with self._lock:
                self._orphan_bindings.add(new_binding)
        elif not deleted:
            with self._lock:
                self._orphan_bindings.add(new_binding)
        if old_binding is not None:
            try:
                self._harness.resume_session(session_id, old_binding)
            except HarnessInvalid:
                self._adopt_store_binding(session_id, old_binding)
            except HarnessError:
                LOGGER.exception(
                    "failed to restore previous harness binding %s",
                    old_binding,
                )
                self._adopt_store_binding(session_id, old_binding)
        self._reclaim_orphan_bindings()

    def _adopt_store_binding(self, session_id: str, binding_id: str) -> None:
        try:
            self._harness.adopt_binding(session_id, binding_id)
        except HarnessError:
            LOGGER.exception("failed to adopt store harness binding")

    def list_approvals(self, session_id: str) -> tuple[dict[str, object], ...]:
        rows = self._store.list_pending_approvals(session_id)
        listed: list[dict[str, object]] = []
        for row in rows:
            arguments: object
            try:
                arguments = json.loads(row.arguments)
            except ValueError:
                arguments = {}
            listed.append(
                {
                    "session_id": row.session_id,
                    "invocation_id": row.invocation_id,
                    "tool": row.tool,
                    "arguments": arguments if isinstance(arguments, dict) else {},
                }
            )
        return tuple(listed)

    def resolve_approval(
        self,
        session_id: str,
        invocation_id: str,
        decision: str,
        operation_id: str,
    ) -> dict[str, object]:
        if self._host_mcp is None:
            raise ControlStoreNotFound("approval is unavailable")
        with self._session_lock(session_id):
            try:
                existing = self._store.find_approval_by_operation(operation_id)
                if existing is not None:
                    replayed = self._host_mcp.resolve_approval(
                        session_id, invocation_id, decision, operation_id
                    )
                    return self._approval_result_with_run_id(replayed, operation_id)
                if self._store.has_active_run(session_id):
                    raise ControlStoreBusy()
                with self._lock:
                    if session_id in self._active:
                        raise ControlStoreBusy()
                resolved = self._host_mcp.resolve_approval(
                    session_id, invocation_id, decision, operation_id
                )
            except ApprovalConflict as exc:
                raise ControlStoreConflict() from exc
            except ApprovalNotFound as exc:
                raise ControlStoreNotFound("unknown approval") from exc
            except ApprovalRejected as exc:
                raise ControlStoreError("INVALID", str(exc)) from exc
            result_text = resolved.get("result_text")
            text = result_text if isinstance(result_text, str) else ""
            resolved_status = resolved.get("status")
            if resolved_status == "failed":
                return resolved
            resolved_invocation = resolved.get("invocation_id")
            prompt_id = (
                resolved_invocation if isinstance(resolved_invocation, str) else invocation_id
            )
            resolved_decision = resolved.get("decision")
            prompt_decision = resolved_decision if isinstance(resolved_decision, str) else decision
            if prompt_decision == "deny":
                prompt = f"Host 拒绝了工具调用 {prompt_id}。说明：{text}"
            else:
                prompt = f"Host 已执行工具调用 {prompt_id}。结果：{text}"
            continuation_id = f"cont-{operation_id}"
            accepted = self._store.accept_continuation(session_id, continuation_id, prompt)
            if accepted.replayed:
                self._raise_if_failed_replay(accepted)
            if not accepted.replayed:
                try:
                    self._ensure_harness_session(session_id)
                except BaseException as exc:
                    self._fail_unstarted_run(accepted.run_id, exc)
                    raise
                turn = _ActiveTurn(
                    session_id=session_id,
                    run_id=accepted.run_id,
                    operation_id=continuation_id,
                    text=prompt,
                )
                worker = threading.Thread(
                    target=self._run_turn,
                    args=(turn,),
                    name=f"session-turn-{accepted.run_id}",
                    daemon=True,
                )
                turn.thread = worker
                with self._lock:
                    self._active[session_id] = turn
                worker.start()
            resolved["run_id"] = accepted.run_id
            self._host_mcp.store_resolve_result(prompt_id, resolved)
            self._emit_status(session_id, self.session_list_status(session_id))
            return resolved

    def wait_until_idle(self, timeout: float = 2.0, session_id: str | None = None) -> bool:
        deadline = time.monotonic() + timeout
        while True:
            with self._lock:
                if session_id is None:
                    active_turns = list(self._active.values())
                else:
                    current = self._active.get(session_id)
                    active_turns = [] if current is None else [current]
            if not active_turns:
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            for active in active_turns:
                if not active.done.wait(timeout=remaining):
                    return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                with self._lock:
                    if session_id is None:
                        return not self._active
                    return session_id not in self._active

    def _session_lock(self, session_id: str) -> threading.RLock:
        with self._lock:
            lock = self._session_locks.get(session_id)
            if lock is None:
                lock = threading.RLock()
                self._session_locks[session_id] = lock
            return lock

    def _approval_result_with_run_id(
        self,
        resolved: dict[str, object],
        operation_id: str,
    ) -> dict[str, object]:
        if isinstance(resolved.get("run_id"), str) and resolved.get("run_id"):
            return resolved
        continuation = self._store.reconcile_operation(f"cont-{operation_id}")
        if continuation is not None and continuation.run_id:
            resolved = dict(resolved)
            resolved["run_id"] = continuation.run_id
        return resolved

    def publish_approval_requested(self, request: ApprovalRequest) -> None:
        self._on_approval_requested(request)

    def publish_approval(
        self,
        session_id: str,
        invocation_id: str,
        tool: str,
        arguments: dict[str, object],
    ) -> None:
        self._on_approval_requested(
            ApprovalRequest(
                session_id=session_id,
                invocation_id=invocation_id,
                tool=tool,
                arguments=arguments,
            )
        )

    def publish_note_written(self, write: NoteWrite) -> None:
        self._on_note_written(write)

    def undo_note(self, session_id: str, write_id: str, operation_id: str) -> dict[str, object]:
        if self._host_mcp is None:
            raise ControlStoreNotFound("note undo is unavailable")
        try:
            return self._host_mcp.undo_note(session_id, write_id, operation_id)
        except NoteUndoConflict as exc:
            raise ControlStoreConflict("note changed") from exc
        except NoteUndoNotFound as exc:
            raise ControlStoreNotFound("unknown write") from exc

    def _on_note_written(self, write: NoteWrite) -> None:
        self._emit(
            "note.written",
            {
                "session_id": write.session_id,
                "write_id": write.write_id,
                "path": write.path,
                "summary": write.summary,
                "sha256": write.sha256,
            },
        )

    def _on_approval_requested(self, request: ApprovalRequest) -> None:
        arguments = dict(request.arguments)
        self._emit(
            "approval.requested",
            {
                "session_id": request.session_id,
                "invocation_id": request.invocation_id,
                "tool": request.tool,
                "arguments": arguments,
            },
        )
        self._emit_status(request.session_id, "pending_approval")

    def _on_tool_progress(self, progress: ToolProgress) -> None:
        with self._lock:
            active = self._active.get(progress.session_id)
            run_id = "" if active is None else active.run_id
        if run_id == "":
            last = self._store.last_terminal_run(progress.session_id)
            run_id = "" if last is None else last.id
        if run_id == "":
            return
        status = progress.status
        if status in {"pending_approval", "cancelled", "timed_out", "unknown"}:
            status = "completed" if status == "pending_approval" else "failed"
        if status not in {"started", "running", "completed", "failed"}:
            status = "running"
        summary = "" if progress.summary is None else progress.summary[:512]
        elapsed = 0 if progress.elapsed_ms is None else progress.elapsed_ms
        self._emit(
            "tool.progress",
            {
                "session_id": progress.session_id,
                "run_id": run_id,
                "invocation_id": progress.invocation_id,
                "tool": progress.tool,
                "status": status,
                "elapsed_ms": elapsed,
                "arguments": {},
                "result_summary": summary,
            },
        )

    def list_sessions(self) -> tuple[dict[str, object], ...]:
        listed: list[dict[str, object]] = []
        for record in self._store.list_sessions():
            listed.append(
                {
                    "session_id": record.session_id,
                    "title": record.title,
                    "status": self.session_list_status(record.session_id),
                }
            )
        return tuple(listed)

    def session_list_status(self, session_id: str) -> str:
        with self._lock:
            if self._closed:
                return "idle"
        try:
            if self._store.has_pending_approval(session_id):
                return "pending_approval"
            if self._store.has_active_run(session_id):
                return "running"
        except Exception:
            return "idle"
        with self._lock:
            if session_id in self._active:
                return "running"
        return "idle"

    def create_session(
        self,
        operation_id: str,
        title: str | None = None,
    ) -> SessionMutationResult:
        created = self._store.create_session(operation_id, title)
        if not created.replayed:
            self._ensure_harness_session(created.session_id)
            self._emit_status(created.session_id, "idle")
        return created

    def rename_session(
        self,
        session_id: str,
        title: str,
        operation_id: str,
    ) -> SessionMutationResult:
        renamed = self._store.rename_session(session_id, title, operation_id)
        if not renamed.replayed:
            self._emit(
                "session.status",
                {"session_id": session_id, "status": "renamed", "title": title},
            )
        return renamed

    def delete_session(self, session_id: str, operation_id: str) -> SessionMutationResult:
        with self._session_lock(session_id):
            if self._store.has_active_run(session_id):
                raise ControlStoreBusy()
            with self._lock:
                if session_id in self._active:
                    raise ControlStoreBusy()
            binding = self._store.get_harness_binding(session_id)
            deleted = self._store.delete_session(session_id, operation_id)
            if deleted.replayed:
                return deleted
            self._converge_session_tools(session_id, "cancelled")
            with self._lock:
                self._opened_sessions.discard(session_id)
            if binding is not None and binding.binding_id:
                with contextlib.suppress(HarnessError):
                    self._harness.close_session(session_id)
                with contextlib.suppress(HarnessError):
                    self._harness.delete_session(session_id)
            self._emit("session.status", {"session_id": session_id, "status": "deleted"})
            return deleted

    def list_queue(self, session_id: str) -> tuple[dict[str, object], ...]:
        self._require_live_session(session_id)
        return tuple(self._queue_item_payload(item) for item in self._store.list_queue(session_id))

    def edit_queue_item(
        self,
        session_id: str,
        queue_id: str,
        text: str,
        operation_id: str,
    ) -> dict[str, object]:
        item = self._store.edit_queue_item(session_id, queue_id, text, operation_id)
        self._emit_queue(session_id)
        return {"session_id": session_id, "item": self._queue_item_payload(item)}

    def cancel_queue_item(
        self,
        session_id: str,
        queue_id: str,
        operation_id: str,
    ) -> dict[str, object]:
        cancelled = self._store.cancel_queue_item(session_id, queue_id, operation_id)
        self._emit_queue(session_id)
        return {"session_id": session_id, "queue_id": cancelled}

    def require_live_session(self, session_id: str) -> None:
        self._require_live_session(session_id)

    def _require_live_session(self, session_id: str) -> SessionRecord:
        record = self._store.get_session(session_id)
        if record is None or record.deleted:
            raise ControlStoreNotFound("unknown session")
        return record

    def _queue_item_payload(self, item: QueueItemRecord) -> dict[str, object]:
        return {
            "queue_id": item.queue_id,
            "operation_id": item.operation_id,
            "text": item.text,
            "position": item.position,
        }

    def _emit_queue(self, session_id: str) -> None:
        self._emit(
            "queue.updated",
            {"session_id": session_id, "items": list(self.list_queue(session_id))},
        )

    def _emit_status(self, session_id: str, status: str) -> None:
        self._emit("session.status", {"session_id": session_id, "status": status})

    def _drain_all_queues(self) -> None:
        for session_id in self._store.sessions_with_queue():
            self._drain_queue(session_id)

    def _drain_queue(self, session_id: str) -> None:
        with self._lock:
            if self._closed:
                return
        try:
            with self._session_lock(session_id):
                if not self._store.session_is_live(session_id):
                    return
                if self._store.has_active_run(session_id):
                    return
                with self._lock:
                    if session_id in self._active:
                        return
                queued = self._store.list_queue(session_id)
                if not queued:
                    return
                head = queued[0]
                accepted = self._store.start_queued_send(session_id, head.operation_id, head.text)
                self._store.pop_queue_head(session_id)
                self._emit_queue(session_id)
                if accepted.replayed:
                    return
                self._launch_accepted(accepted, head.text)
        except Exception:
            LOGGER.exception("queue drain failed")
            return

    def _converge_session_tools(self, session_id: str, status: str) -> None:
        if self._host_mcp is not None:
            self._host_mcp.revoke_session(session_id, converge_status=status)
        else:
            self._store.converge_pending_approvals(session_id, status)

    def _ensure_harness_session(self, session_id: str) -> None:
        with self._lock:
            if session_id in self._opened_sessions:
                return
        binding = self._store.get_harness_binding(session_id)
        if binding is not None and binding.binding_id:
            try:
                self._harness.resume_session(session_id, binding.binding_id)
            except HarnessNotFound:
                binding_id = self._open_creating_binding(session_id)
                try:
                    self._store.save_harness_binding(
                        session_id,
                        binding_id,
                        durable=self._harness.binding_is_durable(session_id),
                    )
                finally:
                    self._finish_creating_binding(binding_id)
            else:
                with self._lock:
                    self._opened_sessions.add(session_id)
                return
        else:
            binding_id = self._open_creating_binding(session_id)
            try:
                self._store.save_harness_binding(
                    session_id,
                    binding_id,
                    durable=self._harness.binding_is_durable(session_id),
                )
            finally:
                self._finish_creating_binding(binding_id)
        with self._lock:
            self._opened_sessions.add(session_id)

    def _open_creating_binding(self, session_id: str) -> str:
        binding_id = self._harness.open_session(session_id)
        with self._lock:
            self._creating_bindings.add(binding_id)
        return binding_id

    def _finish_creating_binding(self, binding_id: str) -> None:
        with self._lock:
            self._creating_bindings.discard(binding_id)

    def _discover_unreferenced_bindings(self) -> None:
        known = set(self._store.list_harness_binding_ids())
        with self._lock:
            creating = set(self._creating_bindings)
        try:
            listed = self._harness.list_bindings()
        except HarnessError:
            LOGGER.exception("failed to list harness bindings for orphan reclaim")
            return
        with self._lock:
            for binding_id in listed:
                if binding_id in known or binding_id in creating:
                    continue
                self._orphan_bindings.add(binding_id)

    def _reclaim_orphan_bindings(self) -> None:
        known = set(self._store.list_harness_binding_ids())
        with self._lock:
            pending = set(self._orphan_bindings)
            creating = set(self._creating_bindings)
        for binding_id in pending:
            if binding_id in known or binding_id in creating:
                if binding_id in known:
                    with self._lock:
                        self._orphan_bindings.discard(binding_id)
                continue
            try:
                self._harness.close_binding(binding_id)
            except HarnessNotFound:
                pass
            except HarnessError:
                LOGGER.exception("failed to close orphan harness binding %s", binding_id)
            except Exception:
                LOGGER.exception("failed to close orphan harness binding %s", binding_id)
            try:
                self._harness.delete_binding(binding_id)
            except HarnessNotFound:
                with self._lock:
                    self._orphan_bindings.discard(binding_id)
            except HarnessError:
                LOGGER.exception("failed to delete orphan harness binding %s", binding_id)
                with self._lock:
                    self._orphan_bindings.add(binding_id)
            except Exception:
                LOGGER.exception("failed to delete orphan harness binding %s", binding_id)
                with self._lock:
                    self._orphan_bindings.add(binding_id)
            else:
                with self._lock:
                    self._orphan_bindings.discard(binding_id)

    def _fail_unstarted_run(self, run_id: str, exc: BaseException) -> None:
        if isinstance(exc, HarnessError):
            code = "CONFLICT" if exc.code == "SESSION_ALREADY_OWNED" else "UNAVAILABLE"
            detail = exc.message
        else:
            code = "INTERNAL"
            detail = INTERNAL_ERROR_MESSAGE
            LOGGER.error("unstarted run failed", exc_info=exc)
        self._store.commit_terminal(
            run_id,
            TerminalOutcome(
                status="failed",
                error_code=code,
                error_message=detail,
                unstarted=True,
            ),
        )

    def _raise_if_failed_replay(self, accepted: AcceptSendResult) -> None:
        run = self._store.get_run(accepted.run_id)
        if run.status != "failed":
            return
        operation = self._store.reconcile_operation(accepted.operation_id)
        if operation is None or operation.assistant_message_id is None:
            return
        target_id = operation.assistant_message_id
        for item in self._store.list_visible_messages(accepted.session_id):
            if item.id != target_id:
                continue
            if not item.unstarted:
                return
            detail = client_error_message(item.error_message, "harness unavailable")
            if item.error_code == "CONFLICT":
                raise HarnessSessionOwned(detail)
            if item.error_code == "INTERNAL":
                raise RuntimeError(detail)
            raise HarnessUnavailable(detail)
        return

    def _prompt_text(self, session_id: str, text: str) -> str:
        last = self._store.last_terminal_run(session_id)
        if last is None:
            return text
        if last.status == "cancelled":
            return f"{CANCEL_NOTICE}\n{text}"
        if last.status == "unknown":
            return f"{RECOVERY_NOTICE}\n{text}"
        return text

    def _run_turn(self, turn: _ActiveTurn) -> None:
        finished_completed = False
        try:
            self._store.mark_running(turn.run_id)
            self._emit(
                "run.started",
                {
                    "session_id": turn.session_id,
                    "run_id": turn.run_id,
                    "operation_id": turn.operation_id,
                },
            )
            self._emit("state.changed", {"session_id": turn.session_id, "state": "running"})
            outcome = TerminalOutcome(status="unknown", draft_text="")
            saw_terminal = False
            prompt = self._prompt_text(turn.session_id, turn.text)
            try:
                for event in self._harness.start_turn(turn.session_id, turn.run_id, prompt):
                    handled = self._handle_turn_event(turn, event)
                    if handled is not None:
                        outcome = handled
                        saw_terminal = True
                        break
            except HarnessError as exc:
                status = "unknown" if turn.draft_text else "failed"
                outcome = TerminalOutcome(
                    status=status,
                    error_code=None if status == "unknown" else "UNAVAILABLE",
                    error_message=None if status == "unknown" else exc.message,
                    draft_text=turn.draft_text,
                )
                saw_terminal = True
            except Exception:
                outcome = TerminalOutcome(status="unknown", draft_text=turn.draft_text)
                saw_terminal = True
            if not saw_terminal:
                outcome = TerminalOutcome(status="unknown", draft_text=turn.draft_text)
            if self._before_commit is not None:
                self._before_commit(turn)
            self._commit_if_still_active(turn, outcome)
            finished_completed = outcome.status == "completed"
        except Exception:
            with contextlib.suppress(Exception):
                self._commit_if_still_active(
                    turn,
                    TerminalOutcome(status="unknown", draft_text=turn.draft_text),
                )
        finally:
            with self._lock:
                current = self._active.get(turn.session_id)
                if current is turn:
                    del self._active[turn.session_id]
            self._emit_terminal_if_needed(turn)
            turn.done.set()
            self._emit("state.changed", {"session_id": turn.session_id, "state": "idle"})
            self._emit_status(turn.session_id, self.session_list_status(turn.session_id))
            if finished_completed:
                self._drain_queue(turn.session_id)

    def _handle_turn_event(self, turn: _ActiveTurn, event: TurnEvent) -> TerminalOutcome | None:
        if isinstance(event, TurnChunk):
            self._accept_chunk(turn, event)
            return None
        if isinstance(event, TurnCompleted):
            return TerminalOutcome(
                status="completed",
                text=event.text,
                draft_text=turn.draft_text,
            )
        if isinstance(event, TurnFailed):
            return TerminalOutcome(
                status="failed",
                error_code=event.code or "UNAVAILABLE",
                error_message=event.message,
                draft_text=turn.draft_text,
            )
        if isinstance(event, TurnCancelled):
            return TerminalOutcome(status="cancelled", draft_text=turn.draft_text)
        return TerminalOutcome(status="unknown", draft_text=turn.draft_text)

    def _accept_chunk(self, turn: _ActiveTurn, event: TurnChunk) -> None:
        with self._lock:
            current = self._active.get(turn.session_id)
            if turn.drop_chunks or turn.terminal_emitted or current is not turn:
                return
            turn.last_seq += 1
            turn.draft_text += event.delta
            seq = turn.last_seq
        self._emit(
            "message.delta",
            {
                "session_id": turn.session_id,
                "run_id": turn.run_id,
                "seq": seq,
                "delta": event.delta,
            },
        )

    def _commit_if_still_active(self, turn: _ActiveTurn, outcome: TerminalOutcome) -> None:
        with self._lock:
            if turn.terminal_emitted:
                return
        try:
            committed = self._store.commit_terminal(turn.run_id, outcome)
        except ControlStoreError:
            return
        with self._lock:
            if turn.terminal_emitted:
                return
        turn.committed_status = committed.status
        turn.committed_message_id = committed.assistant_message_id

    def _emit_terminal_if_needed(self, turn: _ActiveTurn) -> None:
        with self._lock:
            if turn.terminal_emitted:
                return
            status = turn.committed_status
            message_id = turn.committed_message_id
            if status is None or message_id is None:
                return
            turn.terminal_emitted = True
        message = self._assistant_message(turn, status, message_id)
        self._emit(
            "reply.terminal",
            {
                "session_id": turn.session_id,
                "run_id": turn.run_id,
                "status": status,
                "message": message,
            },
        )

    def _assistant_message(
        self,
        turn: _ActiveTurn,
        status: str,
        message_id: str,
    ) -> dict[str, object]:
        if status == "completed":
            text = ""
            for record in self._store.list_visible_messages(turn.session_id):
                if record.id == message_id and record.text is not None:
                    text = record.text
                    break
            return {
                "id": message_id,
                "role": "assistant",
                "status": "completed",
                "text": text,
            }
        if status == "failed":
            error_code = "UNAVAILABLE"
            error_message = "harness failed"
            for record in self._store.list_visible_messages(turn.session_id):
                if record.id == message_id:
                    if record.error_code:
                        error_code = record.error_code
                    if record.error_message:
                        error_message = client_error_message(record.error_message)
                    break
            return {
                "id": message_id,
                "role": "assistant",
                "status": "failed",
                "error": {"code": error_code, "message": error_message},
            }
        return {"id": message_id, "role": "assistant", "status": status}

    def _emit(self, event: str, params: dict[str, object]) -> None:
        payload = SessionEvent(event=event, params=params)
        with self._lock:
            listeners = list(self._listeners)
        for listener in listeners:
            listener(payload)
