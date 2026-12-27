"""SQLite todo store. This module is the only writer of the todos table."""

from __future__ import annotations

import sqlite3
import threading
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

TodoStatus = Literal["open", "done"]
TodoPriority = Literal["low", "normal", "high"]
STATUSES: frozenset[str] = frozenset({"open", "done"})
PRIORITIES: frozenset[str] = frozenset({"low", "normal", "high"})
SCHEMA_PATH = Path(__file__).with_name("schema.sql")
STORE_FILENAME = "todos.sqlite"
MAX_TITLE_LENGTH = 200
MAX_NOTES_LENGTH = 4000


class TodoStoreError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class TodoNotFound(TodoStoreError):
    def __init__(self, todo_id: str) -> None:
        super().__init__(f"todo not found: {todo_id}")
        self.todo_id = todo_id


@dataclass(frozen=True)
class TodoItem:
    id: str
    title: str
    notes: str
    status: TodoStatus
    due_at: str | None
    priority: TodoPriority
    created_at: str
    updated_at: str

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "title": self.title,
            "notes": self.notes,
            "status": self.status,
            "due_at": self.due_at,
            "priority": self.priority,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


def store_path_for(data_dir: Path) -> Path:
    return data_dir / STORE_FILENAME


def parse_due_at(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or value.strip() == "":
        raise TodoStoreError("due_at must be an ISO-8601 timestamp or null")
    text = value.strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise TodoStoreError(f"invalid due_at: {value}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat()


def parse_status(value: object) -> TodoStatus:
    if value not in STATUSES:
        raise TodoStoreError("status must be open or done")
    return cast(TodoStatus, value)


def parse_priority(value: object) -> TodoPriority:
    if value not in PRIORITIES:
        raise TodoStoreError("priority must be low, normal, or high")
    return cast(TodoPriority, value)


def utc_now() -> datetime:
    return datetime.now(UTC)


def normalize_title(title: str) -> str:
    cleaned = title.strip()
    if cleaned == "":
        raise TodoStoreError("title must be a non-empty string")
    if len(cleaned) > MAX_TITLE_LENGTH:
        raise TodoStoreError(f"title exceeds {MAX_TITLE_LENGTH} characters")
    return cleaned


def normalize_notes(notes: str) -> str:
    if len(notes) > MAX_NOTES_LENGTH:
        raise TodoStoreError(f"notes exceeds {MAX_NOTES_LENGTH} characters")
    return notes


class TodoStore:
    def __init__(self, path: Path | str) -> None:
        self._path = path if isinstance(path, str) else str(path)
        if self._path != ":memory:":
            Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self._path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

    @property
    def path(self) -> str:
        return self._path

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def add(
        self,
        title: str,
        *,
        notes: str = "",
        due_at: str | None = None,
        priority: TodoPriority = "normal",
        now: datetime | None = None,
    ) -> TodoItem:
        cleaned = normalize_title(title)
        cleaned_notes = normalize_notes(notes)
        stamp = (now or utc_now()).astimezone(UTC).isoformat()
        item = TodoItem(
            id=uuid.uuid4().hex,
            title=cleaned,
            notes=cleaned_notes,
            status="open",
            due_at=due_at,
            priority=priority,
            created_at=stamp,
            updated_at=stamp,
        )
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO todos (
                    id, title, notes, status, due_at, priority, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.id,
                    item.title,
                    item.notes,
                    item.status,
                    item.due_at,
                    item.priority,
                    item.created_at,
                    item.updated_at,
                ),
            )
        return item

    def get(self, todo_id: str) -> TodoItem | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM todos WHERE id = ?", (todo_id,)).fetchone()
        if row is None:
            return None
        return _row_to_item(row)

    def update(
        self,
        todo_id: str,
        *,
        title: str | None = None,
        notes: str | None = None,
        status: TodoStatus | None = None,
        due_at: str | None | object = ...,
        priority: TodoPriority | None = None,
        now: datetime | None = None,
    ) -> TodoItem:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute("SELECT * FROM todos WHERE id = ?", (todo_id,)).fetchone()
                if row is None:
                    raise TodoNotFound(todo_id)
                current = _row_to_item(row)
                next_title = current.title if title is None else normalize_title(title)
                next_notes = current.notes if notes is None else normalize_notes(notes)
                next_status = current.status if status is None else status
                next_due = current.due_at if due_at is ... else cast(str | None, due_at)
                next_priority = current.priority if priority is None else priority
                stamp = (now or utc_now()).astimezone(UTC).isoformat()
                updated = TodoItem(
                    id=current.id,
                    title=next_title,
                    notes=next_notes,
                    status=next_status,
                    due_at=next_due,
                    priority=next_priority,
                    created_at=current.created_at,
                    updated_at=stamp,
                )
                self._conn.execute(
                    """
                    UPDATE todos
                    SET title = ?, notes = ?, status = ?, due_at = ?, priority = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        updated.title,
                        updated.notes,
                        updated.status,
                        updated.due_at,
                        updated.priority,
                        updated.updated_at,
                        updated.id,
                    ),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        return updated

    def mark_done(self, todo_id: str, *, now: datetime | None = None) -> TodoItem:
        return self.update(todo_id, status="done", now=now)

    def delete(self, todo_ids: Sequence[str]) -> tuple[str, ...]:
        unique: list[str] = []
        seen: set[str] = set()
        for todo_id in todo_ids:
            if todo_id in seen:
                continue
            seen.add(todo_id)
            unique.append(todo_id)
        if not unique:
            raise TodoStoreError("todo_delete requires id or ids")
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                missing = [
                    todo_id
                    for todo_id in unique
                    if self._conn.execute(
                        "SELECT id FROM todos WHERE id = ?", (todo_id,)
                    ).fetchone()
                    is None
                ]
                if missing:
                    raise TodoNotFound(missing[0])
                for todo_id in unique:
                    self._conn.execute("DELETE FROM todos WHERE id = ?", (todo_id,))
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        return tuple(unique)

    def list_todos(
        self,
        *,
        status: TodoStatus | None = None,
        due: bool | None = None,
        overdue: bool | None = None,
        now: datetime | None = None,
    ) -> tuple[TodoItem, ...]:
        clauses: list[str] = []
        params: list[object] = []
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if due is True:
            clauses.append("due_at IS NOT NULL")
        elif due is False:
            clauses.append("due_at IS NULL")
        moment = (now or utc_now()).astimezone(UTC).isoformat()
        if overdue is True:
            clauses.append("status = 'open'")
            clauses.append("due_at IS NOT NULL")
            clauses.append("due_at < ?")
            params.append(moment)
        elif overdue is False:
            clauses.append("(due_at IS NULL OR due_at >= ? OR status = 'done')")
            params.append(moment)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM todos {where} ORDER BY created_at ASC, id ASC"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return tuple(_row_to_item(row) for row in rows)

    def list_due(
        self,
        *,
        overdue_only: bool = False,
        now: datetime | None = None,
    ) -> tuple[TodoItem, ...]:
        overdue = True if overdue_only else None
        return self.list_todos(status="open", due=True, overdue=overdue, now=now)


def _row_to_item(row: sqlite3.Row) -> TodoItem:
    due_raw = row["due_at"]
    due_at = due_raw if isinstance(due_raw, str) else None
    return TodoItem(
        id=str(row["id"]),
        title=str(row["title"]),
        notes=str(row["notes"]),
        status=parse_status(row["status"]),
        due_at=due_at,
        priority=parse_priority(row["priority"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )
