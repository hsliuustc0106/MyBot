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

SCHEMA_VERSION = 1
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

    def accept_send(self, session_id: str, operation_id: str, text: str) -> AcceptSendResult:
        return self._writer.submit(lambda: self._accept_send(session_id, operation_id, text))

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

    def reconcile_operation(self, operation_id: str) -> OperationRecord | None:
        return self._read(lambda conn: self._operation(conn, operation_id))

    def list_visible_messages(self, session_id: str) -> tuple[MessageRecord, ...]:
        def _list(conn: sqlite3.Connection) -> tuple[MessageRecord, ...]:
            rows = conn.execute(
                """
                SELECT id, session_id, role, status, text, error_code, error_message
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
            conn.execute("PRAGMA user_version = 1")

    def _accept_send(self, session_id: str, operation_id: str, text: str) -> AcceptSendResult:
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            existing = self._operation(conn, operation_id)
            if existing is not None:
                if (
                    existing.kind != "message.send"
                    or existing.payload_text != text
                    or existing.session_id != session_id
                ):
                    raise ControlStoreConflict()
                if existing.run_id is None or existing.user_message_id is None:
                    raise ControlStoreError("INVALID", "stored send operation is incomplete")
                conn.execute("COMMIT")
                return AcceptSendResult(
                    session_id=existing.session_id,
                    operation_id=existing.id,
                    user_message_id=existing.user_message_id,
                    run_id=existing.run_id,
                    replayed=True,
                )
            self._ensure_session(conn, session_id)
            if self._active_run(conn, session_id) is not None:
                raise ControlStoreBusy()
            now = _now()
            user_message_id = f"msg-u-{operation_id}"
            run_id = f"run-{operation_id}"
            conn.execute(
                """
                INSERT INTO operations (
                    id, session_id, kind, payload_text, status, run_id,
                    user_message_id, created_at
                ) VALUES (?, ?, 'message.send', ?, 'accepted', ?, ?, ?)
                """,
                (operation_id, session_id, text, run_id, user_message_id, now),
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
            if status == "completed":
                if outcome.text is None:
                    raise ControlStoreError("INVALID", "completed outcome requires text")
                text = outcome.text
            else:
                text = None
                if status == "failed":
                    error_code = outcome.error_code or "UNAVAILABLE"
                    error_message = outcome.error_message or "harness failed"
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
                    error_code, error_message, visible, created_at
                ) VALUES (?, ?, ?, 'assistant', ?, ?, ?, ?, 1, ?)
                """,
                (
                    assistant_id,
                    run.session_id,
                    run_id,
                    status,
                    text,
                    error_code,
                    error_message,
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
            self._history_clear(session_id, operation_id)
            resumed.append(session_id)
        self._purge_expired_drafts()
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

    def _ensure_session(self, conn: sqlite3.Connection, session_id: str) -> None:
        conn.execute(
            """
            INSERT INTO sessions (id, clear_phase, created_at)
            VALUES (?, 0, ?)
            ON CONFLICT(id) DO NOTHING
            """,
            (session_id, _now()),
        )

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


def apply_migrations_for_test(path: Path, target_version: int) -> None:
    """Open a database and migrate up to ``target_version`` without going backwards."""
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        current = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if target_version < current:
            raise ControlStoreError("INVALID", "migrations are forward-only")
        if current < 1 <= target_version:
            conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
            conn.execute("PRAGMA user_version = 1")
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
