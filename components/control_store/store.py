"""Transactional SQLite control store with a single-threaded write executor."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from queue import Queue
from typing import Literal, TypeVar, cast

from control_store.payload import EVENT_RETENTION_DAYS, payload_exceeds_limit

SCHEMA_VERSION = 5
APPROVAL_TERMINAL_STATUSES = frozenset(
    {"approved", "denied", "cancelled", "timed_out", "unknown", "completed", "failed"}
)
APPROVAL_PENDING = "pending_approval"
DRAFT_RETENTION = timedelta(hours=24)
TERMINAL_STATUSES = frozenset({"completed", "cancelled", "failed", "unknown"})
ACTIVE_STATUSES = frozenset({"accepted", "running"})
SCHEMA_PATH = Path(__file__).with_name("schema.sql")

T = TypeVar("T")
ClearPhaseHook = Callable[[int], None]
TerminalStatus = Literal["completed", "cancelled", "failed", "unknown"]


class ControlStoreError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ControlStoreBusy(ControlStoreError):
    def __init__(self, message: str = "session is busy") -> None:
        super().__init__("BUSY", message)


class ControlStoreConflict(ControlStoreError):
    def __init__(self, message: str = "operation payload mismatch") -> None:
        super().__init__("CONFLICT", message)


class ControlStoreNotFound(ControlStoreError):
    def __init__(self, message: str = "not found") -> None:
        super().__init__("NOT_FOUND", message)


@dataclass(frozen=True)
class TerminalOutcome:
    status: TerminalStatus
    text: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    draft_text: str | None = None
    unstarted: bool = False


@dataclass(frozen=True)
class AcceptSendResult:
    session_id: str
    operation_id: str
    user_message_id: str
    run_id: str
    replayed: bool


@dataclass(frozen=True)
class RequestStopResult:
    session_id: str
    run_id: str | None
    status: Literal["cancelled", "idle"]
    stop_requested: bool


@dataclass(frozen=True)
class CommitTerminalResult:
    run_id: str
    status: TerminalStatus
    assistant_message_id: str
    won: bool


@dataclass(frozen=True)
class HistoryClearResult:
    session_id: str
    operation_id: str | None
    cleared: bool


@dataclass(frozen=True)
class RecoverResult:
    unknown_run_ids: tuple[str, ...]
    resumed_clears: tuple[str, ...]


@dataclass(frozen=True)
class MessageRecord:
    id: str
    session_id: str
    role: str
    status: str
    text: str | None
    error_code: str | None
    error_message: str | None
    unstarted: bool = False


@dataclass(frozen=True)
class RunRecord:
    id: str
    session_id: str
    operation_id: str
    status: str
    stop_requested: bool


@dataclass(frozen=True)
class HarnessBinding:
    session_id: str
    binding_id: str | None
    durable: bool


@dataclass(frozen=True)
class OperationRecord:
    id: str
    session_id: str
    kind: str
    payload_text: str | None
    status: str
    run_id: str | None
    user_message_id: str | None
    assistant_message_id: str | None


@dataclass(frozen=True)
class ApprovalRecord:
    invocation_id: str
    session_id: str
    tool: str
    arguments: str
    status: str
    result_text: str | None
    resolve_operation_id: str | None
    resolve_payload: str | None
    resolve_result: str | None


@dataclass(frozen=True)
class SessionRecord:
    session_id: str
    title: str
    updated_at: str
    sort_order: int
    deleted: bool


@dataclass(frozen=True)
class QueueItemRecord:
    queue_id: str
    session_id: str
    operation_id: str
    text: str
    position: int
    accepted_position: int
    status: str


@dataclass(frozen=True)
class AcceptQueueResult:
    session_id: str
    operation_id: str
    queue_id: str
    position: int
    replayed: bool


@dataclass(frozen=True)
class SessionMutationResult:
    session_id: str
    title: str
    replayed: bool


class _WriteExecutor:
    def __init__(self) -> None:
        self._queue: Queue[tuple[Callable[[], object], Future[object]] | None] = Queue()
        self._thread = threading.Thread(target=self._loop, name="control-store-writer", daemon=True)
        self._thread.start()

    def submit(self, work: Callable[[], T]) -> T:
        future: Future[object] = Future()
        self._queue.put((cast(Callable[[], object], work), future))
        return cast(T, future.result())

    def close(self) -> None:
        self._queue.put(None)
        self._thread.join(timeout=5)

    def _loop(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            work, future = item
            try:
                future.set_result(work())
            except Exception as exc:
                future.set_exception(exc)


class ControlStore:
    def __init__(
        self,
        path: Path,
        *,
        crash_after_clear_phase: int | None = None,
        on_clear_phase: ClearPhaseHook | None = None,
    ) -> None:
        self._path = path
        self._crash_after_clear_phase = crash_after_clear_phase
        self._on_clear_phase = on_clear_phase
        self._writer = _WriteExecutor()
        self._write_conn = self._connect()
        self._migrate(self._write_conn)

    def close(self) -> None:
        def _close() -> None:
            self._write_conn.close()

        self._writer.submit(_close)
        self._writer.close()

    def accept_send(
        self,
        session_id: str,
        operation_id: str,
        text: str,
        *,
        mode: str | None = None,
    ) -> AcceptSendResult:
        return self._writer.submit(
            lambda: self._accept_send(session_id, operation_id, text, mode=mode)
        )

    def mark_running(self, run_id: str) -> RunRecord:
        return self._writer.submit(lambda: self._mark_running(run_id))

    def request_stop(self, session_id: str, run_id: str | None = None) -> RequestStopResult:
        return self._writer.submit(lambda: self._request_stop(session_id, run_id))

    def commit_terminal(self, run_id: str, outcome: TerminalOutcome) -> CommitTerminalResult:
        return self._writer.submit(lambda: self._commit_terminal(run_id, outcome))

    def startup_recover(self) -> RecoverResult:
        return self._writer.submit(self._startup_recover)

    def history_clear(
        self,
        session_id: str,
        operation_id: str | None = None,
    ) -> HistoryClearResult:
        return self._writer.submit(lambda: self._history_clear(session_id, operation_id))

    def history_clear_and_rebind(
        self,
        session_id: str,
        new_binding: str,
        operation_id: str | None = None,
        *,
        durable: bool = True,
    ) -> HistoryClearResult:
        return self._writer.submit(
            lambda: self._history_clear_and_rebind(
                session_id,
                new_binding,
                operation_id,
                durable=durable,
            )
        )

    def reconcile_operation(self, operation_id: str) -> OperationRecord | None:
        return self._read(lambda conn: self._operation(conn, operation_id))

    def list_visible_messages(self, session_id: str) -> tuple[MessageRecord, ...]:
        def _list(conn: sqlite3.Connection) -> tuple[MessageRecord, ...]:
            rows = conn.execute(
                """
                SELECT id, session_id, role, status, text, error_code, error_message, unstarted
                FROM messages
                WHERE session_id = ? AND visible = 1
                ORDER BY created_at, id
                """,
                (session_id,),
            ).fetchall()
            return tuple(_message_from_row(row) for row in rows)

        return self._read(_list)

    def get_run(self, run_id: str) -> RunRecord:
        def _get(conn: sqlite3.Connection) -> RunRecord:
            row = conn.execute(
                """
                SELECT id, session_id, operation_id, status, stop_requested
                FROM runs WHERE id = ?
                """,
                (run_id,),
            ).fetchone()
            if row is None:
                raise ControlStoreNotFound("unknown run")
            return _run_from_row(row)

        return self._read(_get)

    def assistant_message_count(self, run_id: str) -> int:
        def _count(conn: sqlite3.Connection) -> int:
            row = conn.execute(
                "SELECT COUNT(*) FROM messages WHERE run_id = ? AND role = 'assistant'",
                (run_id,),
            ).fetchone()
            assert row is not None
            return int(row[0])

        return self._read(_count)

    def user_version(self) -> int:
        return self._read(lambda conn: int(conn.execute("PRAGMA user_version").fetchone()[0]))

    def save_harness_binding(
        self,
        session_id: str,
        binding_id: str,
        *,
        durable: bool = True,
    ) -> None:
        self._writer.submit(
            lambda: self._save_harness_binding(session_id, binding_id, durable=durable)
        )

    def get_harness_binding(self, session_id: str) -> HarnessBinding | None:
        def _get(conn: sqlite3.Connection) -> HarnessBinding | None:
            row = conn.execute(
                """
                SELECT session_id, binding_id, durable
                FROM harness_bindings WHERE session_id = ?
                """,
                (session_id,),
            ).fetchone()
            if row is None:
                return None
            return HarnessBinding(
                session_id=str(row["session_id"]),
                binding_id=None if row["binding_id"] is None else str(row["binding_id"]),
                durable=bool(row["durable"]),
            )

        return self._read(_get)

    def list_harness_binding_ids(self) -> tuple[str, ...]:
        def _list(conn: sqlite3.Connection) -> tuple[str, ...]:
            rows = conn.execute(
                """
                SELECT binding_id FROM harness_bindings
                WHERE binding_id IS NOT NULL AND binding_id != ''
                """
            ).fetchall()
            return tuple(str(row["binding_id"]) for row in rows)

        return self._read(_list)

    def last_terminal_run(self, session_id: str) -> RunRecord | None:
        def _get(conn: sqlite3.Connection) -> RunRecord | None:
            clear_row = conn.execute(
                """
                SELECT id FROM events
                WHERE session_id = ? AND kind = 'history.clear.phase3'
                ORDER BY id DESC
                LIMIT 1
                """,
                (session_id,),
            ).fetchone()
            if clear_row is None:
                row = conn.execute(
                    """
                    SELECT id, session_id, operation_id, status, stop_requested
                    FROM runs
                    WHERE session_id = ?
                      AND status IN ('completed', 'cancelled', 'failed', 'unknown')
                    ORDER BY rowid DESC
                    LIMIT 1
                    """,
                    (session_id,),
                ).fetchone()
            else:
                clear_at = conn.execute(
                    "SELECT created_at FROM events WHERE id = ?",
                    (int(clear_row["id"]),),
                ).fetchone()
                boundary = "" if clear_at is None else str(clear_at["created_at"])
                row = conn.execute(
                    """
                    SELECT id, session_id, operation_id, status, stop_requested
                    FROM runs
                    WHERE session_id = ?
                      AND status IN ('completed', 'cancelled', 'failed', 'unknown')
                      AND COALESCE(terminal_at, created_at) > ?
                    ORDER BY rowid DESC
                    LIMIT 1
                    """,
                    (session_id, boundary),
                ).fetchone()
            if row is None:
                return None
            return _run_from_row(row)

        return self._read(_get)

    def has_active_run(self, session_id: str) -> bool:
        def _get(conn: sqlite3.Connection) -> bool:
            return self._active_run(conn, session_id) is not None

        return self._read(_get)

    def insert_approval(
        self,
        invocation_id: str,
        session_id: str,
        tool: str,
        arguments: str,
    ) -> ApprovalRecord:
        return self._writer.submit(
            lambda: self._insert_approval(invocation_id, session_id, tool, arguments)
        )

    def get_approval(self, invocation_id: str) -> ApprovalRecord | None:
        return self._read(lambda conn: self._approval(conn, invocation_id))

    def list_pending_approvals(self, session_id: str) -> tuple[ApprovalRecord, ...]:
        def _list(conn: sqlite3.Connection) -> tuple[ApprovalRecord, ...]:
            rows = conn.execute(
                """
                SELECT invocation_id, session_id, tool, arguments, status, result_text,
                       resolve_operation_id, resolve_payload, resolve_result
                FROM approvals
                WHERE session_id = ? AND status = ?
                ORDER BY created_at, invocation_id
                """,
                (session_id, APPROVAL_PENDING),
            ).fetchall()
            return tuple(_approval_from_row(row) for row in rows)

        return self._read(_list)

    def find_approval_by_operation(self, operation_id: str) -> ApprovalRecord | None:
        def _get(conn: sqlite3.Connection) -> ApprovalRecord | None:
            row = conn.execute(
                """
                SELECT invocation_id, session_id, tool, arguments, status, result_text,
                       resolve_operation_id, resolve_payload, resolve_result
                FROM approvals WHERE resolve_operation_id = ?
                """,
                (operation_id,),
            ).fetchone()
            if row is None:
                return None
            return _approval_from_row(row)

        return self._read(_get)

    def claim_approval_resolution(
        self,
        invocation_id: str,
        operation_id: str,
        payload: str,
    ) -> ApprovalRecord:
        return self._writer.submit(
            lambda: self._claim_approval_resolution(invocation_id, operation_id, payload)
        )

    def update_approval_resolve_result(
        self,
        invocation_id: str,
        resolve_result: str,
    ) -> ApprovalRecord:
        return self._writer.submit(
            lambda: self._update_approval_resolve_result(invocation_id, resolve_result)
        )

    def mark_approval_terminal(
        self,
        invocation_id: str,
        status: str,
        *,
        result_text: str | None = None,
        resolve_operation_id: str | None = None,
        resolve_payload: str | None = None,
        resolve_result: str | None = None,
    ) -> ApprovalRecord:
        return self._writer.submit(
            lambda: self._mark_approval_terminal(
                invocation_id,
                status,
                result_text=result_text,
                resolve_operation_id=resolve_operation_id,
                resolve_payload=resolve_payload,
                resolve_result=resolve_result,
            )
        )

    def converge_pending_approvals(
        self,
        session_id: str | None,
        status: str,
    ) -> tuple[str, ...]:
        return self._writer.submit(lambda: self._converge_pending_approvals(session_id, status))

    def accept_continuation(
        self,
        session_id: str,
        operation_id: str,
        prompt: str,
    ) -> AcceptSendResult:
        return self._writer.submit(
            lambda: self._accept_continuation(session_id, operation_id, prompt)
        )

    def ensure_session(self, session_id: str) -> SessionRecord:
        return self._writer.submit(lambda: self._ensure_session_record(session_id))

    def list_sessions(self) -> tuple[SessionRecord, ...]:
        return self._read(self._list_sessions)

    def get_session(self, session_id: str) -> SessionRecord | None:
        return self._read(lambda conn: self._session_record(conn, session_id))

    def session_is_live(self, session_id: str) -> bool:
        record = self.get_session(session_id)
        return record is not None and not record.deleted

    def create_session(
        self,
        operation_id: str,
        title: str | None = None,
    ) -> SessionMutationResult:
        return self._writer.submit(lambda: self._create_session(operation_id, title))

    def rename_session(
        self,
        session_id: str,
        title: str,
        operation_id: str,
    ) -> SessionMutationResult:
        return self._writer.submit(lambda: self._rename_session(session_id, title, operation_id))

    def delete_session(self, session_id: str, operation_id: str) -> SessionMutationResult:
        return self._writer.submit(lambda: self._delete_session(session_id, operation_id))

    def enqueue_send(
        self,
        session_id: str,
        operation_id: str,
        text: str,
    ) -> AcceptQueueResult:
        return self._writer.submit(lambda: self._enqueue_send(session_id, operation_id, text))

    def list_queue(self, session_id: str) -> tuple[QueueItemRecord, ...]:
        return self._read(lambda conn: self._list_queue(conn, session_id))

    def edit_queue_item(
        self,
        session_id: str,
        queue_id: str,
        text: str,
        operation_id: str,
    ) -> QueueItemRecord:
        return self._writer.submit(
            lambda: self._edit_queue_item(session_id, queue_id, text, operation_id)
        )

    def cancel_queue_item(
        self,
        session_id: str,
        queue_id: str,
        operation_id: str,
    ) -> str:
        return self._writer.submit(
            lambda: self._cancel_queue_item(session_id, queue_id, operation_id)
        )

    def pop_queue_head(self, session_id: str) -> QueueItemRecord | None:
        return self._writer.submit(lambda: self._pop_queue_head(session_id))

    def start_queued_send(self, session_id: str, operation_id: str, text: str) -> AcceptSendResult:
        return self.accept_send(session_id, operation_id, text, mode="queue")

    def sessions_with_queue(self) -> tuple[str, ...]:
        return self._read(self._sessions_with_queue)

    def has_pending_approval(self, session_id: str) -> bool:
        return bool(self.list_pending_approvals(session_id))

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path, check_same_thread=False, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        return conn

    def _read(self, work: Callable[[sqlite3.Connection], T]) -> T:
        conn = self._connect()
        try:
            return work(conn)
        finally:
            conn.close()

    def _migrate(self, conn: sqlite3.Connection) -> None:
        current = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if current > SCHEMA_VERSION:
            raise ControlStoreError("INVALID", "database user_version is newer than this binary")
        if current == SCHEMA_VERSION:
            return
        if current < 1:
            conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
            conn.execute("PRAGMA user_version = 5")
            return
        if current < 2:
            _migrate_to_v2(conn)
            conn.execute("PRAGMA user_version = 2")
            current = 2
        if current < 3:
            _migrate_to_v3(conn)
            conn.execute("PRAGMA user_version = 3")
            current = 3
        if current < 4:
            _migrate_to_v4(conn)
            conn.execute("PRAGMA user_version = 4")
            current = 4
        if current < 5:
            _migrate_to_v5(conn)
            conn.execute("PRAGMA user_version = 5")

    def _accept_send(
        self,
        session_id: str,
        operation_id: str,
        text: str,
        *,
        mode: str | None = None,
    ) -> AcceptSendResult:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            existing = self._operation(conn, operation_id)
            if existing is None and payload_exceeds_limit(text):
                raise ControlStoreError("INVALID", "message text exceeds byte limit")
            if existing is not None:
                stored_mode = self._operation_mode(conn, operation_id)
                if (
                    existing.kind != "message.send"
                    or existing.payload_text != text
                    or existing.session_id != session_id
                    or stored_mode != mode
                ):
                    raise ControlStoreConflict()
                if existing.run_id is None or existing.user_message_id is None:
                    if stored_mode != "queue":
                        raise ControlStoreError("INVALID", "stored send operation is incomplete")
                    promoted = self._promote_queued_send_locked(
                        conn, session_id, operation_id, text
                    )
                    conn.execute("COMMIT")
                    return promoted
                conn.execute("COMMIT")
                return AcceptSendResult(
                    session_id=existing.session_id,
                    operation_id=existing.id,
                    user_message_id=existing.user_message_id,
                    run_id=existing.run_id,
                    replayed=True,
                )
            self._ensure_session(conn, session_id)
            self._require_live_session(conn, session_id)
            if self._active_run(conn, session_id) is not None:
                raise ControlStoreBusy()
            now = _now()
            user_message_id = f"msg-u-{operation_id}"
            run_id = f"run-{operation_id}"
            conn.execute(
                """
                INSERT INTO operations (
                    id, session_id, kind, payload_text, status, run_id,
                    user_message_id, created_at, mode
                ) VALUES (?, ?, 'message.send', ?, 'accepted', ?, ?, ?, ?)
                """,
                (operation_id, session_id, text, run_id, user_message_id, now, mode),
            )
            conn.execute(
                """
                INSERT INTO messages (
                    id, session_id, run_id, role, status, text, visible, created_at
                ) VALUES (?, ?, ?, 'user', 'delivered', ?, 1, ?)
                """,
                (user_message_id, session_id, run_id, text, now),
            )
            conn.execute(
                """
                INSERT INTO runs (
                    id, session_id, operation_id, status, stop_requested, created_at
                ) VALUES (?, ?, ?, 'accepted', 0, ?)
                """,
                (run_id, session_id, operation_id, now),
            )
            self._append_event(
                conn, session_id, run_id, "send.accepted", {"operation_id": operation_id}
            )
            conn.execute("COMMIT")
            return AcceptSendResult(
                session_id=session_id,
                operation_id=operation_id,
                user_message_id=user_message_id,
                run_id=run_id,
                replayed=False,
            )
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _promote_queued_send_locked(
        self,
        conn: sqlite3.Connection,
        session_id: str,
        operation_id: str,
        text: str,
    ) -> AcceptSendResult:
        self._require_live_session(conn, session_id)
        if self._active_run(conn, session_id) is not None:
            raise ControlStoreBusy()
        now = _now()
        user_message_id = f"msg-u-{operation_id}"
        run_id = f"run-{operation_id}"
        conn.execute(
            """
            UPDATE operations
            SET run_id = ?, user_message_id = ?, status = 'accepted'
            WHERE id = ?
            """,
            (run_id, user_message_id, operation_id),
        )
        conn.execute(
            """
            INSERT INTO messages (
                id, session_id, run_id, role, status, text, visible, created_at
            ) VALUES (?, ?, ?, 'user', 'delivered', ?, 1, ?)
            """,
            (user_message_id, session_id, run_id, text, now),
        )
        conn.execute(
            """
            INSERT INTO runs (
                id, session_id, operation_id, status, stop_requested, created_at
            ) VALUES (?, ?, ?, 'accepted', 0, ?)
            """,
            (run_id, session_id, operation_id, now),
        )
        self._append_event(
            conn, session_id, run_id, "send.accepted", {"operation_id": operation_id}
        )
        return AcceptSendResult(
            session_id=session_id,
            operation_id=operation_id,
            user_message_id=user_message_id,
            run_id=run_id,
            replayed=False,
        )

    def _mark_running(self, run_id: str) -> RunRecord:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            run = self._require_run(conn, run_id)
            if run.status in TERMINAL_STATUSES:
                conn.execute("COMMIT")
                return run
            conn.execute(
                "UPDATE runs SET status = 'running' WHERE id = ? AND status = 'accepted'",
                (run_id,),
            )
            conn.execute(
                "UPDATE operations SET status = 'running' WHERE id = ?",
                (run.operation_id,),
            )
            self._append_event(conn, run.session_id, run_id, "run.running", {})
            conn.execute("COMMIT")
            return self._require_run(conn, run_id)
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _request_stop(self, session_id: str, run_id: str | None) -> RequestStopResult:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            active = self._active_run(conn, session_id)
            if active is None or (run_id is not None and active.id != run_id):
                conn.execute("COMMIT")
                return RequestStopResult(
                    session_id=session_id,
                    run_id=None,
                    status="idle",
                    stop_requested=False,
                )
            conn.execute(
                """
                UPDATE runs SET stop_requested = 1
                WHERE id = ? AND status IN ('accepted', 'running')
                """,
                (active.id,),
            )
            self._append_event(conn, session_id, active.id, "run.stop_requested", {})
            conn.execute("COMMIT")
            return RequestStopResult(
                session_id=session_id,
                run_id=active.id,
                status="cancelled",
                stop_requested=True,
            )
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _commit_terminal(self, run_id: str, outcome: TerminalOutcome) -> CommitTerminalResult:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            run = self._require_run(conn, run_id)
            existing = conn.execute(
                """
                SELECT id FROM messages
                WHERE run_id = ? AND role = 'assistant'
                """,
                (run_id,),
            ).fetchone()
            if run.status in TERMINAL_STATUSES:
                if existing is None:
                    raise ControlStoreError("INVALID", "terminal run is missing assistant message")
                conn.execute("COMMIT")
                return CommitTerminalResult(
                    run_id=run_id,
                    status=cast(TerminalStatus, run.status),
                    assistant_message_id=str(existing["id"]),
                    won=False,
                )
            status: TerminalStatus = "cancelled" if run.stop_requested else outcome.status
            assistant_id = f"msg-a-{run.operation_id}"
            text: str | None
            error_code: str | None = None
            error_message: str | None = None
            unstarted = False
            if status == "completed":
                if outcome.text is None:
                    raise ControlStoreError("INVALID", "completed outcome requires text")
                text = outcome.text
            else:
                text = None
                if status == "failed":
                    error_code = outcome.error_code or "UNAVAILABLE"
                    error_message = outcome.error_message or "harness failed"
                    unstarted = outcome.unstarted
            now = _now()
            updated = conn.execute(
                """
                UPDATE runs
                SET status = ?, terminal_at = ?
                WHERE id = ? AND status IN ('accepted', 'running')
                """,
                (status, now, run_id),
            )
            if updated.rowcount != 1:
                raise ControlStoreError("INVALID", "terminal CAS lost the run row")
            conn.execute(
                """
                INSERT INTO messages (
                    id, session_id, run_id, role, status, text,
                    error_code, error_message, unstarted, visible, created_at
                ) VALUES (?, ?, ?, 'assistant', ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    assistant_id,
                    run.session_id,
                    run_id,
                    status,
                    text,
                    error_code,
                    error_message,
                    1 if unstarted else 0,
                    now,
                ),
            )
            conn.execute(
                """
                UPDATE operations
                SET status = ?, assistant_message_id = ?, error_code = ?, error_message = ?
                WHERE id = ?
                """,
                (status, assistant_id, error_code, error_message, run.operation_id),
            )
            if status != "completed":
                draft = (
                    outcome.draft_text if outcome.draft_text is not None else (outcome.text or "")
                )
                expires = (datetime.now(UTC) + DRAFT_RETENTION).isoformat()
                conn.execute(
                    """
                    INSERT INTO run_drafts (run_id, session_id, draft_text, created_at, expires_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(run_id) DO UPDATE SET
                        draft_text = excluded.draft_text,
                        expires_at = excluded.expires_at
                    """,
                    (run_id, run.session_id, draft, now, expires),
                )
            self._append_event(conn, run.session_id, run_id, "run.terminal", {"status": status})
            conn.execute("COMMIT")
            return CommitTerminalResult(
                run_id=run_id,
                status=status,
                assistant_message_id=assistant_id,
                won=True,
            )
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _startup_recover(self) -> RecoverResult:
        conn = self._write_conn
        unknown_ids: list[str] = []
        resumed: list[str] = []
        conn.execute("BEGIN IMMEDIATE")
        try:
            rows = conn.execute(
                "SELECT id FROM runs WHERE status IN ('accepted', 'running')"
            ).fetchall()
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        for row in rows:
            run_id = str(row["id"])
            committed = self._commit_terminal(
                run_id,
                TerminalOutcome(status="unknown", draft_text=""),
            )
            if committed.status == "unknown":
                unknown_ids.append(run_id)
        clear_rows = self._write_conn.execute(
            """
            SELECT sessions.id AS session_id, tombstones.operation_id AS operation_id
            FROM sessions
            LEFT JOIN tombstones ON tombstones.session_id = sessions.id
            WHERE sessions.clear_phase > 0
            """
        ).fetchall()
        for row in clear_rows:
            session_id = str(row["session_id"])
            operation_id = None if row["operation_id"] is None else str(row["operation_id"])
            pending = self._write_conn.execute(
                "SELECT pending_delete FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if pending is not None and int(pending["pending_delete"]) == 1:
                if operation_id is None:
                    continue
                self._delete_session(session_id, operation_id)
            else:
                self._history_clear(session_id, operation_id)
            resumed.append(session_id)
        pending_deletes = self._write_conn.execute(
            """
            SELECT id FROM sessions
            WHERE pending_delete = 1 AND deleted = 0 AND clear_phase = 0
            """
        ).fetchall()
        for row in pending_deletes:
            session_id = str(row["id"])
            op_row = self._write_conn.execute(
                """
                SELECT id FROM operations
                WHERE session_id = ? AND kind = 'session.delete'
                ORDER BY created_at DESC LIMIT 1
                """,
                (session_id,),
            ).fetchone()
            if op_row is None:
                continue
            self._delete_session(session_id, str(op_row["id"]))
            resumed.append(session_id)
        self._converge_pending_approvals(None, "unknown")
        self._purge_expired_drafts()
        self._purge_expired_events()
        return RecoverResult(unknown_run_ids=tuple(unknown_ids), resumed_clears=tuple(resumed))

    def _history_clear(
        self,
        session_id: str,
        operation_id: str | None,
    ) -> HistoryClearResult:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            self._ensure_session(conn, session_id)
            if self._active_run(conn, session_id) is not None:
                raise ControlStoreBusy()
            if operation_id is not None:
                existing = self._operation(conn, operation_id)
                if existing is not None:
                    if existing.kind != "history.clear" or existing.session_id != session_id:
                        raise ControlStoreConflict()
                    if existing.status == "completed":
                        conn.execute("COMMIT")
                        return HistoryClearResult(
                            session_id=session_id,
                            operation_id=operation_id,
                            cleared=True,
                        )
            phase_row = conn.execute(
                "SELECT clear_phase FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            assert phase_row is not None
            phase = int(phase_row["clear_phase"])
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

        self._converge_pending_approvals(session_id, "cancelled")
        self._drop_queued_items(session_id)
        if phase == 0:
            self._clear_phase_1(session_id, operation_id)
            self._maybe_crash(1)
            phase = 1
        if phase == 1:
            self._clear_phase_2(session_id)
            self._maybe_crash(2)
            phase = 2
        if phase == 2:
            self._clear_phase_3(session_id, operation_id)
            self._maybe_crash(3)
        return HistoryClearResult(session_id=session_id, operation_id=operation_id, cleared=True)

    def _history_clear_and_rebind(
        self,
        session_id: str,
        new_binding: str,
        operation_id: str | None,
        *,
        durable: bool,
    ) -> HistoryClearResult:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            self._ensure_session(conn, session_id)
            if self._active_run(conn, session_id) is not None:
                raise ControlStoreBusy()
            if operation_id is not None:
                existing = self._operation(conn, operation_id)
                if existing is not None:
                    if existing.kind != "history.clear" or existing.session_id != session_id:
                        raise ControlStoreConflict()
                    if existing.status == "completed":
                        conn.execute("COMMIT")
                        return HistoryClearResult(
                            session_id=session_id,
                            operation_id=operation_id,
                            cleared=True,
                        )
            now = _now()
            conn.execute(
                "UPDATE messages SET visible = 0 WHERE session_id = ?",
                (session_id,),
            )
            conn.execute(
                """
                INSERT INTO harness_bindings (session_id, binding_id, durable, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    binding_id = excluded.binding_id,
                    durable = excluded.durable,
                    updated_at = excluded.updated_at
                """,
                (session_id, new_binding, 1 if durable else 0, now),
            )
            conn.execute("DELETE FROM tombstones WHERE session_id = ?", (session_id,))
            conn.execute("UPDATE sessions SET clear_phase = 0 WHERE id = ?", (session_id,))
            if operation_id is not None:
                conn.execute(
                    """
                    INSERT INTO operations (
                        id, session_id, kind, payload_text, status, created_at
                    ) VALUES (?, ?, 'history.clear', NULL, 'completed', ?)
                    ON CONFLICT(id) DO UPDATE SET status = 'completed'
                    """,
                    (operation_id, session_id, now),
                )
            self._append_event(conn, session_id, None, "history.clear.phase3", {})
            self._cancel_pending_approvals_locked(conn, session_id, "cancelled")
            conn.execute(
                "DELETE FROM queue_items WHERE session_id = ? AND status = 'queued'",
                (session_id,),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        return HistoryClearResult(session_id=session_id, operation_id=operation_id, cleared=True)

    def _clear_phase_1(self, session_id: str, operation_id: str | None) -> None:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            now = _now()
            conn.execute(
                """
                INSERT INTO tombstones (session_id, operation_id, phase, created_at)
                VALUES (?, ?, 1, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    operation_id = excluded.operation_id,
                    phase = 1
                """,
                (session_id, operation_id, now),
            )
            conn.execute("UPDATE sessions SET clear_phase = 1 WHERE id = ?", (session_id,))
            if operation_id is not None:
                conn.execute(
                    """
                    INSERT INTO operations (
                        id, session_id, kind, payload_text, status, created_at
                    ) VALUES (?, ?, 'history.clear', NULL, 'accepted', ?)
                    ON CONFLICT(id) DO NOTHING
                    """,
                    (operation_id, session_id, now),
                )
            self._append_event(conn, session_id, None, "history.clear.phase1", {})
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        self._notify_phase(1)

    def _clear_phase_2(self, session_id: str) -> None:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                "UPDATE messages SET visible = 0 WHERE session_id = ?",
                (session_id,),
            )
            conn.execute(
                "UPDATE tombstones SET phase = 2 WHERE session_id = ?",
                (session_id,),
            )
            conn.execute("UPDATE sessions SET clear_phase = 2 WHERE id = ?", (session_id,))
            self._append_event(conn, session_id, None, "history.clear.phase2", {})
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        self._notify_phase(2)

    def _clear_phase_3(self, session_id: str, operation_id: str | None) -> None:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            now = _now()
            conn.execute(
                """
                INSERT INTO harness_bindings (session_id, binding_id, durable, updated_at)
                VALUES (?, NULL, 0, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    binding_id = NULL,
                    durable = 0,
                    updated_at = excluded.updated_at
                """,
                (session_id, now),
            )
            conn.execute("DELETE FROM tombstones WHERE session_id = ?", (session_id,))
            conn.execute("UPDATE sessions SET clear_phase = 0 WHERE id = ?", (session_id,))
            if operation_id is not None:
                conn.execute(
                    "UPDATE operations SET status = 'completed' WHERE id = ?",
                    (operation_id,),
                )
            self._append_event(conn, session_id, None, "history.clear.phase3", {})
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        self._notify_phase(3)

    def _maybe_crash(self, phase: int) -> None:
        if self._crash_after_clear_phase == phase:
            raise RuntimeError(f"injected crash after history.clear phase {phase}")

    def _notify_phase(self, phase: int) -> None:
        if self._on_clear_phase is not None:
            self._on_clear_phase(phase)

    def _purge_expired_drafts(self) -> None:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("DELETE FROM run_drafts WHERE expires_at < ?", (_now(),))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _purge_expired_events(self) -> None:
        cutoff = (datetime.now(UTC) - timedelta(days=EVENT_RETENTION_DAYS)).isoformat()
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                """
                DELETE FROM events
                WHERE created_at < ?
                  AND NOT (
                    kind = 'history.clear.phase3'
                    AND id IN (
                      SELECT MAX(id) FROM events
                      WHERE kind = 'history.clear.phase3'
                      GROUP BY session_id
                    )
                  )
                """,
                (cutoff,),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _save_harness_binding(self, session_id: str, binding_id: str, *, durable: bool) -> None:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            self._ensure_session(conn, session_id)
            conn.execute(
                """
                INSERT INTO harness_bindings (session_id, binding_id, durable, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    binding_id = excluded.binding_id,
                    durable = excluded.durable,
                    updated_at = excluded.updated_at
                """,
                (session_id, binding_id, 1 if durable else 0, _now()),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _ensure_session_record(self, session_id: str) -> SessionRecord:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            self._ensure_session(conn, session_id)
            record = self._session_record(conn, session_id)
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        if record is None:
            raise ControlStoreNotFound("unknown session")
        return record

    def _ensure_session(self, conn: sqlite3.Connection, session_id: str) -> None:
        now = _now()
        title = "default" if session_id == "sess-1" else session_id
        conn.execute(
            """
            INSERT INTO sessions (
                id, clear_phase, created_at, title, updated_at, sort_order, deleted, pending_delete
            )
            VALUES (?, 0, ?, ?, ?, 0, 0, 0)
            ON CONFLICT(id) DO NOTHING
            """,
            (session_id, now, title, now),
        )

    def _require_live_session(self, conn: sqlite3.Connection, session_id: str) -> SessionRecord:
        record = self._session_record(conn, session_id)
        if record is None or record.deleted:
            raise ControlStoreNotFound("unknown session")
        return record

    def _session_record(self, conn: sqlite3.Connection, session_id: str) -> SessionRecord | None:
        row = conn.execute(
            """
            SELECT id, title, updated_at, sort_order, deleted
            FROM sessions WHERE id = ?
            """,
            (session_id,),
        ).fetchone()
        if row is None:
            return None
        return SessionRecord(
            session_id=str(row["id"]),
            title=str(row["title"]),
            updated_at=str(row["updated_at"]),
            sort_order=int(row["sort_order"]),
            deleted=bool(row["deleted"]),
        )

    def _list_sessions(self, conn: sqlite3.Connection) -> tuple[SessionRecord, ...]:
        rows = conn.execute(
            """
            SELECT id, title, updated_at, sort_order, deleted
            FROM sessions
            WHERE deleted = 0
            ORDER BY sort_order, created_at, id
            """
        ).fetchall()
        return tuple(
            SessionRecord(
                session_id=str(row["id"]),
                title=str(row["title"]),
                updated_at=str(row["updated_at"]),
                sort_order=int(row["sort_order"]),
                deleted=False,
            )
            for row in rows
        )

    def _touch_session(self, conn: sqlite3.Connection, session_id: str) -> None:
        conn.execute(
            "UPDATE sessions SET updated_at = ? WHERE id = ?",
            (_now(), session_id),
        )

    def _operation_mode(self, conn: sqlite3.Connection, operation_id: str) -> str | None:
        row = conn.execute("SELECT mode FROM operations WHERE id = ?", (operation_id,)).fetchone()
        if row is None or row["mode"] is None:
            return None
        return str(row["mode"])

    def _drop_queued_items(self, session_id: str) -> None:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                "DELETE FROM queue_items WHERE session_id = ? AND status = 'queued'",
                (session_id,),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _create_session(self, operation_id: str, title: str | None) -> SessionMutationResult:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            existing = self._operation(conn, operation_id)
            if existing is not None:
                if existing.kind != "session.create":
                    raise ControlStoreConflict()
                stored_title = existing.payload_text or ""
                wanted = "" if title is None else title
                if stored_title != wanted:
                    raise ControlStoreConflict()
                record = self._require_live_session(conn, existing.session_id)
                conn.execute("COMMIT")
                return SessionMutationResult(
                    session_id=record.session_id,
                    title=record.title,
                    replayed=True,
                )
            if title is not None and title == "":
                raise ControlStoreError("INVALID", "bad title")
            count_row = conn.execute("SELECT COUNT(*) AS n FROM sessions").fetchone()
            assert count_row is not None
            next_index = int(count_row["n"]) + 1
            session_id = f"sess-{next_index}"
            while self._session_record(conn, session_id) is not None:
                next_index += 1
                session_id = f"sess-{next_index}"
            title_text = title if title is not None else f"session-{next_index}"
            now = _now()
            conn.execute(
                """
                INSERT INTO sessions (
                    id, clear_phase, created_at, title, updated_at,
                    sort_order, deleted, pending_delete
                ) VALUES (?, 0, ?, ?, ?, ?, 0, 0)
                """,
                (session_id, now, title_text, now, next_index),
            )
            conn.execute(
                """
                INSERT INTO operations (
                    id, session_id, kind, payload_text, status, created_at
                ) VALUES (?, ?, 'session.create', ?, 'completed', ?)
                """,
                (operation_id, session_id, "" if title is None else title, now),
            )
            conn.execute("COMMIT")
            return SessionMutationResult(session_id=session_id, title=title_text, replayed=False)
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _rename_session(
        self,
        session_id: str,
        title: str,
        operation_id: str,
    ) -> SessionMutationResult:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            existing = self._operation(conn, operation_id)
            if existing is not None:
                if (
                    existing.kind != "session.rename"
                    or existing.session_id != session_id
                    or existing.payload_text != title
                ):
                    raise ControlStoreConflict()
                record = self._require_live_session(conn, session_id)
                conn.execute("COMMIT")
                return SessionMutationResult(
                    session_id=session_id,
                    title=record.title,
                    replayed=True,
                )
            if title == "":
                raise ControlStoreError("INVALID", "bad title")
            self._require_live_session(conn, session_id)
            now = _now()
            conn.execute(
                "UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?",
                (title, now, session_id),
            )
            conn.execute(
                """
                INSERT INTO operations (
                    id, session_id, kind, payload_text, status, created_at
                ) VALUES (?, ?, 'session.rename', ?, 'completed', ?)
                """,
                (operation_id, session_id, title, now),
            )
            conn.execute("COMMIT")
            return SessionMutationResult(session_id=session_id, title=title, replayed=False)
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _delete_session(self, session_id: str, operation_id: str) -> SessionMutationResult:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            existing = self._operation(conn, operation_id)
            if existing is not None:
                if existing.kind != "session.delete" or existing.session_id != session_id:
                    raise ControlStoreConflict()
                if existing.status == "completed":
                    conn.execute("COMMIT")
                    record = self._session_record(conn, session_id)
                    title = "" if record is None else record.title
                    return SessionMutationResult(
                        session_id=session_id,
                        title=title,
                        replayed=True,
                    )
            else:
                self._require_live_session(conn, session_id)
                if self._active_run(conn, session_id) is not None:
                    raise ControlStoreBusy()
                now = _now()
                conn.execute(
                    """
                    INSERT INTO operations (
                        id, session_id, kind, payload_text, status, created_at
                    ) VALUES (?, ?, 'session.delete', NULL, 'accepted', ?)
                    """,
                    (operation_id, session_id, now),
                )
                conn.execute(
                    "UPDATE sessions SET pending_delete = 1, updated_at = ? WHERE id = ?",
                    (now, session_id),
                )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        self._history_clear(session_id, None)
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            now = _now()
            conn.execute(
                """
                UPDATE sessions
                SET deleted = 1, pending_delete = 0, updated_at = ?
                WHERE id = ?
                """,
                (now, session_id),
            )
            conn.execute(
                "UPDATE operations SET status = 'completed' WHERE id = ?",
                (operation_id,),
            )
            conn.execute(
                """
                INSERT INTO harness_bindings (session_id, binding_id, durable, updated_at)
                VALUES (?, NULL, 0, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    binding_id = NULL,
                    durable = 0,
                    updated_at = excluded.updated_at
                """,
                (session_id, now),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        record = self.get_session(session_id)
        title = "" if record is None else record.title
        return SessionMutationResult(session_id=session_id, title=title, replayed=False)

    def _enqueue_send(self, session_id: str, operation_id: str, text: str) -> AcceptQueueResult:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            existing = self._operation(conn, operation_id)
            if existing is None and payload_exceeds_limit(text):
                raise ControlStoreError("INVALID", "message text exceeds byte limit")
            if existing is not None:
                stored_mode = self._operation_mode(conn, operation_id)
                if (
                    existing.kind != "message.send"
                    or existing.payload_text != text
                    or existing.session_id != session_id
                    or stored_mode != "queue"
                ):
                    raise ControlStoreConflict()
                item = self._queue_item_by_operation(conn, operation_id)
                if item is None:
                    raise ControlStoreError("INVALID", "stored queue operation is incomplete")
                conn.execute("COMMIT")
                return AcceptQueueResult(
                    session_id=session_id,
                    operation_id=operation_id,
                    queue_id=item.queue_id,
                    position=item.accepted_position,
                    replayed=True,
                )
            self._require_live_session(conn, session_id)
            if self._active_run(conn, session_id) is None:
                raise ControlStoreError("INVALID", "queue requires a running session")
            queued = self._list_queue(conn, session_id)
            position = len(queued) + 1
            queue_id = f"q-{uuid.uuid4()}"
            now = _now()
            conn.execute(
                """
                INSERT INTO operations (
                    id, session_id, kind, payload_text, status, created_at, mode
                ) VALUES (?, ?, 'message.send', ?, 'accepted', ?, 'queue')
                """,
                (operation_id, session_id, text, now),
            )
            conn.execute(
                """
                INSERT INTO queue_items (
                    queue_id, session_id, operation_id, text, accepted_position,
                    status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'queued', ?, ?)
                """,
                (queue_id, session_id, operation_id, text, position, now, now),
            )
            self._touch_session(conn, session_id)
            conn.execute("COMMIT")
            return AcceptQueueResult(
                session_id=session_id,
                operation_id=operation_id,
                queue_id=queue_id,
                position=position,
                replayed=False,
            )
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _list_queue(self, conn: sqlite3.Connection, session_id: str) -> tuple[QueueItemRecord, ...]:
        rows = conn.execute(
            """
            SELECT queue_id, session_id, operation_id, text, accepted_position, status
            FROM queue_items
            WHERE session_id = ? AND status = 'queued'
            ORDER BY created_at, queue_id
            """,
            (session_id,),
        ).fetchall()
        items: list[QueueItemRecord] = []
        for index, row in enumerate(rows, start=1):
            items.append(
                QueueItemRecord(
                    queue_id=str(row["queue_id"]),
                    session_id=str(row["session_id"]),
                    operation_id=str(row["operation_id"]),
                    text=str(row["text"]),
                    position=index,
                    accepted_position=int(row["accepted_position"]),
                    status=str(row["status"]),
                )
            )
        return tuple(items)

    def _queue_item_by_operation(
        self,
        conn: sqlite3.Connection,
        operation_id: str,
    ) -> QueueItemRecord | None:
        row = conn.execute(
            """
            SELECT queue_id, session_id, operation_id, text, accepted_position, status
            FROM queue_items WHERE operation_id = ?
            """,
            (operation_id,),
        ).fetchone()
        if row is None:
            return None
        return QueueItemRecord(
            queue_id=str(row["queue_id"]),
            session_id=str(row["session_id"]),
            operation_id=str(row["operation_id"]),
            text=str(row["text"]),
            position=int(row["accepted_position"]),
            accepted_position=int(row["accepted_position"]),
            status=str(row["status"]),
        )

    def _edit_queue_item(
        self,
        session_id: str,
        queue_id: str,
        text: str,
        operation_id: str,
    ) -> QueueItemRecord:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            existing = self._operation(conn, operation_id)
            payload = json.dumps({"queue_id": queue_id, "text": text}, sort_keys=True)
            if existing is not None:
                if (
                    existing.kind != "queue.edit"
                    or existing.session_id != session_id
                    or existing.payload_text != payload
                ):
                    raise ControlStoreConflict()
                items = self._list_queue(conn, session_id)
                for item in items:
                    if item.queue_id == queue_id:
                        conn.execute("COMMIT")
                        return item
                raise ControlStoreNotFound("unknown queue item")
            if payload_exceeds_limit(text) or text == "":
                raise ControlStoreError("INVALID", "message text exceeds byte limit")
            self._require_live_session(conn, session_id)
            row = conn.execute(
                """
                SELECT queue_id FROM queue_items
                WHERE queue_id = ? AND session_id = ? AND status = 'queued'
                """,
                (queue_id, session_id),
            ).fetchone()
            if row is None:
                raise ControlStoreNotFound("unknown queue item")
            now = _now()
            conn.execute(
                "UPDATE queue_items SET text = ?, updated_at = ? WHERE queue_id = ?",
                (text, now, queue_id),
            )
            conn.execute(
                """
                UPDATE operations SET payload_text = ?
                WHERE id = (
                    SELECT operation_id FROM queue_items WHERE queue_id = ?
                )
                """,
                (text, queue_id),
            )
            conn.execute(
                """
                INSERT INTO operations (
                    id, session_id, kind, payload_text, status, created_at
                ) VALUES (?, ?, 'queue.edit', ?, 'completed', ?)
                """,
                (operation_id, session_id, payload, now),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        items = self.list_queue(session_id)
        for item in items:
            if item.queue_id == queue_id:
                return item
        raise ControlStoreNotFound("unknown queue item")

    def _cancel_queue_item(self, session_id: str, queue_id: str, operation_id: str) -> str:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            existing = self._operation(conn, operation_id)
            if existing is not None:
                if (
                    existing.kind != "queue.cancel"
                    or existing.session_id != session_id
                    or existing.payload_text != queue_id
                ):
                    raise ControlStoreConflict()
                conn.execute("COMMIT")
                return queue_id
            self._require_live_session(conn, session_id)
            row = conn.execute(
                """
                SELECT queue_id FROM queue_items
                WHERE queue_id = ? AND session_id = ? AND status = 'queued'
                """,
                (queue_id, session_id),
            ).fetchone()
            if row is None:
                raise ControlStoreNotFound("unknown queue item")
            now = _now()
            conn.execute(
                """
                UPDATE queue_items SET status = 'cancelled', updated_at = ?
                WHERE queue_id = ?
                """,
                (now, queue_id),
            )
            conn.execute(
                """
                INSERT INTO operations (
                    id, session_id, kind, payload_text, status, created_at
                ) VALUES (?, ?, 'queue.cancel', ?, 'completed', ?)
                """,
                (operation_id, session_id, queue_id, now),
            )
            conn.execute("COMMIT")
            return queue_id
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _pop_queue_head(self, session_id: str) -> QueueItemRecord | None:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            items = self._list_queue(conn, session_id)
            if not items:
                conn.execute("COMMIT")
                return None
            head = items[0]
            now = _now()
            conn.execute(
                "UPDATE queue_items SET status = 'started', updated_at = ? WHERE queue_id = ?",
                (now, head.queue_id),
            )
            conn.execute("COMMIT")
            return head
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _sessions_with_queue(self, conn: sqlite3.Connection) -> tuple[str, ...]:
        rows = conn.execute(
            """
            SELECT DISTINCT queue_items.session_id
            FROM queue_items
            JOIN sessions ON sessions.id = queue_items.session_id
            WHERE queue_items.status = 'queued' AND sessions.deleted = 0
            ORDER BY queue_items.session_id
            """
        ).fetchall()
        return tuple(str(row["session_id"]) for row in rows)

    def _insert_approval(
        self,
        invocation_id: str,
        session_id: str,
        tool: str,
        arguments: str,
    ) -> ApprovalRecord:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            self._ensure_session(conn, session_id)
            now = _now()
            conn.execute(
                """
                INSERT INTO approvals (
                    invocation_id, session_id, tool, arguments, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (invocation_id, session_id, tool, arguments, APPROVAL_PENDING, now, now),
            )
            conn.execute("COMMIT")
            record = self._approval(conn, invocation_id)
            assert record is not None
            return record
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _approval(self, conn: sqlite3.Connection, invocation_id: str) -> ApprovalRecord | None:
        row = conn.execute(
            """
            SELECT invocation_id, session_id, tool, arguments, status, result_text,
                   resolve_operation_id, resolve_payload, resolve_result
            FROM approvals WHERE invocation_id = ?
            """,
            (invocation_id,),
        ).fetchone()
        if row is None:
            return None
        return _approval_from_row(row)

    def _claim_approval_resolution(
        self,
        invocation_id: str,
        operation_id: str,
        payload: str,
    ) -> ApprovalRecord:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            current = self._approval(conn, invocation_id)
            if current is None:
                raise ControlStoreNotFound("unknown approval")
            if current.resolve_operation_id is not None:
                if (
                    current.resolve_operation_id == operation_id
                    and current.resolve_payload == payload
                ):
                    conn.execute("COMMIT")
                    return current
                raise ControlStoreConflict()
            if current.status != APPROVAL_PENDING:
                raise ControlStoreError("INVALID", "approval is no longer pending")
            updated = conn.execute(
                """
                UPDATE approvals
                SET resolve_operation_id = ?, resolve_payload = ?, updated_at = ?
                WHERE invocation_id = ?
                  AND status = ?
                  AND resolve_operation_id IS NULL
                """,
                (operation_id, payload, _now(), invocation_id, APPROVAL_PENDING),
            )
            if updated.rowcount != 1:
                raise ControlStoreConflict()
            conn.execute("COMMIT")
            claimed = self._approval(conn, invocation_id)
            assert claimed is not None
            return claimed
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _update_approval_resolve_result(
        self,
        invocation_id: str,
        resolve_result: str,
    ) -> ApprovalRecord:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            current = self._approval(conn, invocation_id)
            if current is None:
                raise ControlStoreNotFound("unknown approval")
            conn.execute(
                """
                UPDATE approvals
                SET resolve_result = ?, updated_at = ?
                WHERE invocation_id = ?
                """,
                (resolve_result, _now(), invocation_id),
            )
            conn.execute("COMMIT")
            updated = self._approval(conn, invocation_id)
            assert updated is not None
            return updated
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _mark_approval_terminal(
        self,
        invocation_id: str,
        status: str,
        *,
        result_text: str | None,
        resolve_operation_id: str | None,
        resolve_payload: str | None,
        resolve_result: str | None,
    ) -> ApprovalRecord:
        if status not in APPROVAL_TERMINAL_STATUSES:
            raise ControlStoreError("INVALID", "approval terminal status is invalid")
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            current = self._approval(conn, invocation_id)
            if current is None:
                raise ControlStoreNotFound("unknown approval")
            if current.status != APPROVAL_PENDING:
                conn.execute("COMMIT")
                return current
            conn.execute(
                """
                UPDATE approvals
                SET status = ?, result_text = ?, resolve_operation_id = ?,
                    resolve_payload = ?, resolve_result = ?, updated_at = ?
                WHERE invocation_id = ? AND status = ?
                """,
                (
                    status,
                    result_text,
                    resolve_operation_id,
                    resolve_payload,
                    resolve_result,
                    _now(),
                    invocation_id,
                    APPROVAL_PENDING,
                ),
            )
            conn.execute("COMMIT")
            updated = self._approval(conn, invocation_id)
            assert updated is not None
            return updated
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _cancel_pending_approvals_locked(
        self,
        conn: sqlite3.Connection,
        session_id: str | None,
        status: str,
    ) -> tuple[str, ...]:
        if session_id is None:
            rows = conn.execute(
                "SELECT invocation_id FROM approvals WHERE status = ?",
                (APPROVAL_PENDING,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT invocation_id FROM approvals
                WHERE session_id = ? AND status = ?
                """,
                (session_id, APPROVAL_PENDING),
            ).fetchall()
        ids = tuple(str(row["invocation_id"]) for row in rows)
        now = _now()
        for invocation_id in ids:
            conn.execute(
                """
                UPDATE approvals
                SET status = ?, updated_at = ?
                WHERE invocation_id = ? AND status = ?
                """,
                (status, now, invocation_id, APPROVAL_PENDING),
            )
        return ids

    def _converge_pending_approvals(self, session_id: str | None, status: str) -> tuple[str, ...]:
        if status not in APPROVAL_TERMINAL_STATUSES:
            raise ControlStoreError("INVALID", "approval converge status is invalid")
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            ids = self._cancel_pending_approvals_locked(conn, session_id, status)
            conn.execute("COMMIT")
            return ids
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _accept_continuation(
        self,
        session_id: str,
        operation_id: str,
        prompt: str,
    ) -> AcceptSendResult:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            existing = self._operation(conn, operation_id)
            if existing is not None:
                if (
                    existing.kind != "approval.continuation"
                    or existing.payload_text != prompt
                    or existing.session_id != session_id
                ):
                    raise ControlStoreConflict()
                if existing.run_id is None:
                    raise ControlStoreError("INVALID", "stored continuation is incomplete")
                conn.execute("COMMIT")
                return AcceptSendResult(
                    session_id=existing.session_id,
                    operation_id=existing.id,
                    user_message_id=existing.user_message_id or "",
                    run_id=existing.run_id,
                    replayed=True,
                )
            self._ensure_session(conn, session_id)
            self._require_live_session(conn, session_id)
            if self._active_run(conn, session_id) is not None:
                raise ControlStoreBusy()
            now = _now()
            run_id = f"run-{operation_id}"
            conn.execute(
                """
                INSERT INTO operations (
                    id, session_id, kind, payload_text, status, run_id, created_at
                ) VALUES (?, ?, 'approval.continuation', ?, 'accepted', ?, ?)
                """,
                (operation_id, session_id, prompt, run_id, now),
            )
            conn.execute(
                """
                INSERT INTO runs (
                    id, session_id, operation_id, status, stop_requested, created_at
                ) VALUES (?, ?, ?, 'accepted', 0, ?)
                """,
                (run_id, session_id, operation_id, now),
            )
            self._append_event(
                conn,
                session_id,
                run_id,
                "approval.continuation",
                {"operation_id": operation_id},
            )
            conn.execute("COMMIT")
            return AcceptSendResult(
                session_id=session_id,
                operation_id=operation_id,
                user_message_id="",
                run_id=run_id,
                replayed=False,
            )
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _active_run(self, conn: sqlite3.Connection, session_id: str) -> RunRecord | None:
        row = conn.execute(
            """
            SELECT id, session_id, operation_id, status, stop_requested
            FROM runs
            WHERE session_id = ? AND status IN ('accepted', 'running')
            """,
            (session_id,),
        ).fetchone()
        if row is None:
            return None
        return _run_from_row(row)

    def _require_run(self, conn: sqlite3.Connection, run_id: str) -> RunRecord:
        row = conn.execute(
            """
            SELECT id, session_id, operation_id, status, stop_requested
            FROM runs WHERE id = ?
            """,
            (run_id,),
        ).fetchone()
        if row is None:
            raise ControlStoreNotFound("unknown run")
        return _run_from_row(row)

    def _operation(self, conn: sqlite3.Connection, operation_id: str) -> OperationRecord | None:
        row = conn.execute(
            """
            SELECT id, session_id, kind, payload_text, status, run_id,
                   user_message_id, assistant_message_id
            FROM operations WHERE id = ?
            """,
            (operation_id,),
        ).fetchone()
        if row is None:
            return None
        return OperationRecord(
            id=str(row["id"]),
            session_id=str(row["session_id"]),
            kind=str(row["kind"]),
            payload_text=None if row["payload_text"] is None else str(row["payload_text"]),
            status=str(row["status"]),
            run_id=None if row["run_id"] is None else str(row["run_id"]),
            user_message_id=(
                None if row["user_message_id"] is None else str(row["user_message_id"])
            ),
            assistant_message_id=(
                None if row["assistant_message_id"] is None else str(row["assistant_message_id"])
            ),
        )

    def _append_event(
        self,
        conn: sqlite3.Connection,
        session_id: str,
        run_id: str | None,
        kind: str,
        payload: dict[str, str],
    ) -> None:
        conn.execute(
            """
            INSERT INTO events (session_id, run_id, kind, payload, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (session_id, run_id, kind, json.dumps(payload, sort_keys=True), _now()),
        )


_SCHEMA_V1 = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    clear_phase INTEGER NOT NULL DEFAULT 0 CHECK (clear_phase BETWEEN 0 AND 3),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS operations (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    kind TEXT NOT NULL CHECK (kind IN ('message.send', 'history.clear', 'reply.stop')),
    payload_text TEXT,
    status TEXT NOT NULL CHECK (
        status IN ('accepted', 'running', 'completed', 'cancelled', 'failed', 'unknown')
    ),
    run_id TEXT,
    user_message_id TEXT,
    assistant_message_id TEXT,
    error_code TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    run_id TEXT,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    status TEXT NOT NULL,
    text TEXT,
    error_code TEXT,
    error_message TEXT,
    visible INTEGER NOT NULL DEFAULT 1 CHECK (visible IN (0, 1)),
    created_at TEXT NOT NULL,
    CHECK (
        (role = 'user' AND status = 'delivered' AND text IS NOT NULL)
        OR (role = 'assistant' AND status = 'completed' AND text IS NOT NULL)
        OR (
            role = 'assistant'
            AND status IN ('cancelled', 'unknown')
            AND text IS NULL
        )
        OR (
            role = 'assistant'
            AND status = 'failed'
            AND text IS NULL
            AND error_code IS NOT NULL
            AND error_message IS NOT NULL
        )
    )
);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    operation_id TEXT NOT NULL UNIQUE REFERENCES operations(id),
    status TEXT NOT NULL CHECK (
        status IN ('accepted', 'running', 'completed', 'cancelled', 'failed', 'unknown')
    ),
    stop_requested INTEGER NOT NULL DEFAULT 0 CHECK (stop_requested IN (0, 1)),
    created_at TEXT NOT NULL,
    terminal_at TEXT
);

CREATE TABLE IF NOT EXISTS run_drafts (
    run_id TEXT PRIMARY KEY REFERENCES runs(id),
    session_id TEXT NOT NULL REFERENCES sessions(id),
    draft_text TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    run_id TEXT,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tombstones (
    session_id TEXT PRIMARY KEY REFERENCES sessions(id),
    operation_id TEXT,
    phase INTEGER NOT NULL CHECK (phase BETWEEN 1 AND 3),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS harness_bindings (
    session_id TEXT PRIMARY KEY REFERENCES sessions(id),
    binding_id TEXT,
    durable INTEGER NOT NULL DEFAULT 1 CHECK (durable IN (0, 1)),
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_runs_session_status ON runs(session_id, status);
CREATE INDEX IF NOT EXISTS idx_messages_session_visible ON messages(session_id, visible);
"""


def _migrate_to_v2(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.executescript(
        """
        CREATE TABLE operations_v2 (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL REFERENCES sessions(id),
            kind TEXT NOT NULL CHECK (
                kind IN (
                    'message.send',
                    'history.clear',
                    'reply.stop',
                    'approval.continuation'
                )
            ),
            payload_text TEXT,
            status TEXT NOT NULL CHECK (
                status IN (
                    'accepted', 'running', 'completed', 'cancelled', 'failed', 'unknown'
                )
            ),
            run_id TEXT,
            user_message_id TEXT,
            assistant_message_id TEXT,
            error_code TEXT,
            error_message TEXT,
            created_at TEXT NOT NULL
        );
        INSERT INTO operations_v2 SELECT * FROM operations;
        DROP TABLE operations;
        ALTER TABLE operations_v2 RENAME TO operations;
        CREATE TABLE IF NOT EXISTS approvals (
            invocation_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL REFERENCES sessions(id),
            tool TEXT NOT NULL,
            arguments TEXT NOT NULL,
            status TEXT NOT NULL CHECK (
                status IN (
                    'pending_approval',
                    'approved',
                    'denied',
                    'cancelled',
                    'timed_out',
                    'unknown',
                    'completed'
                )
            ),
            result_text TEXT,
            resolve_operation_id TEXT UNIQUE,
            resolve_payload TEXT,
            resolve_result TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_approvals_session_status
            ON approvals(session_id, status);
        """
    )
    conn.execute("PRAGMA foreign_keys = ON")


def _migrate_to_v3(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.executescript(
        """
        CREATE TABLE approvals_v3 (
            invocation_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL REFERENCES sessions(id),
            tool TEXT NOT NULL,
            arguments TEXT NOT NULL,
            status TEXT NOT NULL CHECK (
                status IN (
                    'pending_approval',
                    'approved',
                    'denied',
                    'cancelled',
                    'timed_out',
                    'unknown',
                    'completed',
                    'failed'
                )
            ),
            result_text TEXT,
            resolve_operation_id TEXT UNIQUE,
            resolve_payload TEXT,
            resolve_result TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        INSERT INTO approvals_v3 SELECT * FROM approvals;
        DROP TABLE approvals;
        ALTER TABLE approvals_v3 RENAME TO approvals;
        CREATE INDEX IF NOT EXISTS idx_approvals_session_status
            ON approvals(session_id, status);
        """
    )
    conn.execute("PRAGMA foreign_keys = ON")


def _migrate_to_v4(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA foreign_keys = OFF")
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(sessions)").fetchall()}
    if "title" not in columns:
        conn.execute("ALTER TABLE sessions ADD COLUMN title TEXT NOT NULL DEFAULT 'default'")
    if "updated_at" not in columns:
        conn.execute("ALTER TABLE sessions ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''")
    if "sort_order" not in columns:
        conn.execute("ALTER TABLE sessions ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0")
    if "deleted" not in columns:
        conn.execute("ALTER TABLE sessions ADD COLUMN deleted INTEGER NOT NULL DEFAULT 0")
    if "pending_delete" not in columns:
        conn.execute("ALTER TABLE sessions ADD COLUMN pending_delete INTEGER NOT NULL DEFAULT 0")
    conn.execute("UPDATE sessions SET updated_at = created_at WHERE updated_at = ''")
    conn.execute("UPDATE sessions SET title = 'default' WHERE id = 'sess-1' AND title = 'default'")
    op_columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(operations)").fetchall()}
    conn.executescript(
        """
        CREATE TABLE operations_v4 (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL REFERENCES sessions(id),
            kind TEXT NOT NULL CHECK (
                kind IN (
                    'message.send',
                    'history.clear',
                    'reply.stop',
                    'approval.continuation',
                    'session.create',
                    'session.rename',
                    'session.delete',
                    'queue.edit',
                    'queue.cancel'
                )
            ),
            payload_text TEXT,
            status TEXT NOT NULL CHECK (
                status IN (
                    'accepted', 'running', 'completed', 'cancelled', 'failed', 'unknown'
                )
            ),
            run_id TEXT,
            user_message_id TEXT,
            assistant_message_id TEXT,
            error_code TEXT,
            error_message TEXT,
            created_at TEXT NOT NULL,
            mode TEXT
        );
        """
    )
    if "mode" in op_columns:
        conn.execute("INSERT INTO operations_v4 SELECT * FROM operations")
    else:
        conn.execute(
            """
            INSERT INTO operations_v4 (
                id, session_id, kind, payload_text, status, run_id, user_message_id,
                assistant_message_id, error_code, error_message, created_at, mode
            )
            SELECT id, session_id, kind, payload_text, status, run_id, user_message_id,
                   assistant_message_id, error_code, error_message, created_at, NULL
            FROM operations
            """
        )
    conn.execute("DROP TABLE operations")
    conn.execute("ALTER TABLE operations_v4 RENAME TO operations")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS queue_items (
            queue_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL REFERENCES sessions(id),
            operation_id TEXT NOT NULL UNIQUE,
            text TEXT NOT NULL,
            accepted_position INTEGER NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('queued', 'cancelled', 'started')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_queue_session_status
            ON queue_items(session_id, status);
        """
    )
    conn.execute("PRAGMA foreign_keys = ON")


def _migrate_to_v5(conn: sqlite3.Connection) -> None:
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(messages)").fetchall()}
    if "unstarted" not in columns:
        conn.execute(
            "ALTER TABLE messages ADD COLUMN unstarted INTEGER NOT NULL DEFAULT 0 "
            "CHECK (unstarted IN (0, 1))"
        )
    conn.execute(
        """
        UPDATE messages
        SET unstarted = 1,
            error_message = substr(error_message, 11)
        WHERE error_message LIKE 'unstarted:%'
        """
    )
    conn.execute(
        """
        UPDATE operations
        SET error_message = substr(error_message, 11)
        WHERE error_message LIKE 'unstarted:%'
        """
    )


def apply_migrations_for_test(path: Path, target_version: int) -> None:
    """Open a database and migrate up to ``target_version`` without going backwards."""
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        current = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if target_version < current:
            raise ControlStoreError("INVALID", "migrations are forward-only")
        if current < 1 <= target_version:
            conn.executescript(_SCHEMA_V1)
            conn.execute("PRAGMA user_version = 1")
            current = 1
        if current < 2 <= target_version:
            _migrate_to_v2(conn)
            conn.execute("PRAGMA user_version = 2")
            current = 2
        if current < 3 <= target_version:
            _migrate_to_v3(conn)
            conn.execute("PRAGMA user_version = 3")
            current = 3
        if current < 4 <= target_version:
            _migrate_to_v4(conn)
            conn.execute("PRAGMA user_version = 4")
            current = 4
        if current < 5 <= target_version:
            _migrate_to_v5(conn)
            conn.execute("PRAGMA user_version = 5")
    finally:
        conn.close()


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _message_from_row(row: sqlite3.Row) -> MessageRecord:
    return MessageRecord(
        id=str(row["id"]),
        session_id=str(row["session_id"]),
        role=str(row["role"]),
        status=str(row["status"]),
        text=None if row["text"] is None else str(row["text"]),
        error_code=None if row["error_code"] is None else str(row["error_code"]),
        error_message=None if row["error_message"] is None else str(row["error_message"]),
        unstarted=bool(row["unstarted"]),
    )


def _approval_from_row(row: sqlite3.Row) -> ApprovalRecord:
    return ApprovalRecord(
        invocation_id=str(row["invocation_id"]),
        session_id=str(row["session_id"]),
        tool=str(row["tool"]),
        arguments=str(row["arguments"]),
        status=str(row["status"]),
        result_text=None if row["result_text"] is None else str(row["result_text"]),
        resolve_operation_id=(
            None if row["resolve_operation_id"] is None else str(row["resolve_operation_id"])
        ),
        resolve_payload=None if row["resolve_payload"] is None else str(row["resolve_payload"]),
        resolve_result=None if row["resolve_result"] is None else str(row["resolve_result"]),
    )


def _run_from_row(row: sqlite3.Row) -> RunRecord:
    return RunRecord(
        id=str(row["id"]),
        session_id=str(row["session_id"]),
        operation_id=str(row["operation_id"]),
        status=str(row["status"]),
        stop_requested=bool(row["stop_requested"]),
    )


def new_operation_id() -> str:
    return uuid.uuid4().hex
