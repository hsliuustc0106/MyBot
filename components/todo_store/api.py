"""Public todo_store API."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from todo_store.store import (
    MAX_NOTES_LENGTH,
    MAX_TITLE_LENGTH,
    PRIORITIES,
    STATUSES,
    STORE_FILENAME,
    TodoItem,
    TodoNotFound,
    TodoPriority,
    TodoStatus,
    TodoStore,
    TodoStoreError,
    parse_due_at,
    parse_priority,
    parse_status,
    store_path_for,
)


class TodoQuery(Protocol):
    def list_todos(
        self,
        *,
        status: TodoStatus | None = None,
        due: bool | None = None,
        overdue: bool | None = None,
        now: datetime | None = None,
    ) -> tuple[TodoItem, ...]: ...

    def list_due(
        self,
        *,
        overdue_only: bool = False,
        now: datetime | None = None,
    ) -> tuple[TodoItem, ...]: ...

    def mark_done(self, todo_id: str, *, now: datetime | None = None) -> TodoItem: ...


__all__ = [
    "PRIORITIES",
    "STATUSES",
    "MAX_NOTES_LENGTH",
    "MAX_TITLE_LENGTH",
    "STORE_FILENAME",
    "TodoItem",
    "TodoNotFound",
    "TodoPriority",
    "TodoQuery",
    "TodoStatus",
    "TodoStore",
    "TodoStoreError",
    "parse_due_at",
    "parse_priority",
    "parse_status",
    "store_path_for",
]
