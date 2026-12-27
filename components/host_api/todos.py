"""Host todo tools. Persistence stays in todo_store."""

from __future__ import annotations

import json
from typing import cast

from todo_store.api import (
    TodoNotFound,
    TodoStore,
    TodoStoreError,
    parse_due_at,
    parse_priority,
    parse_status,
)

TODO_TOOLS: tuple[str, ...] = (
    "todo_list",
    "todo_add",
    "todo_update",
    "todo_done",
    "todo_delete",
)

TodoSpec = tuple[str, str, dict[str, object], bool]


def todo_tool_specs() -> tuple[TodoSpec, ...]:
    return (
        (
            "todo_list",
            "List self-managed todos. Optional status, due, and overdue filters.",
            {
                "type": "object",
                "properties": {
                    "status": {
                        "type": "string",
                        "enum": ["open", "done", "all"],
                        "description": "Filter by status. Default all.",
                    },
                    "due": {
                        "type": "boolean",
                        "description": (
                            "If true, only items with due_at. If false, only items without due_at."
                        ),
                    },
                    "overdue": {
                        "type": "boolean",
                        "description": "If true, only open items whose due_at is in the past.",
                    },
                },
                "additionalProperties": False,
            },
            False,
        ),
        (
            "todo_add",
            "Create an open todo.",
            {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "notes": {"type": "string"},
                    "due_at": {"type": "string", "description": "Optional ISO-8601 due time."},
                    "priority": {"type": "string", "enum": ["low", "normal", "high"]},
                },
                "required": ["title"],
                "additionalProperties": False,
            },
            False,
        ),
        (
            "todo_update",
            "Update fields of an existing todo.",
            {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "title": {"type": "string"},
                    "notes": {"type": "string"},
                    "status": {"type": "string", "enum": ["open", "done"]},
                    "due_at": {"description": "ISO-8601 due time, or null to clear."},
                    "priority": {"type": "string", "enum": ["low", "normal", "high"]},
                },
                "required": ["id"],
                "additionalProperties": False,
            },
            False,
        ),
        (
            "todo_done",
            "Mark a todo as done.",
            {
                "type": "object",
                "properties": {"id": {"type": "string"}},
                "required": ["id"],
                "additionalProperties": False,
            },
            False,
        ),
        (
            "todo_delete",
            "Hard-delete one todo or a batch. Requires Host approval.",
            {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "ids": {"type": "array", "items": {"type": "string"}},
                },
                "additionalProperties": False,
            },
            True,
        ),
    )


def execute_todo_tool(store: TodoStore, name: str, arguments: dict[str, object]) -> str:
    try:
        if name == "todo_list":
            return _list(store, arguments)
        if name == "todo_add":
            return _add(store, arguments)
        if name == "todo_update":
            return _update(store, arguments)
        if name == "todo_done":
            return _done(store, arguments)
        if name == "todo_delete":
            return _delete(store, arguments)
    except TodoNotFound:
        raise
    except TodoStoreError as exc:
        raise ValueError(exc.message) from exc
    raise ValueError(f"unknown tool: {name}")


def validate_todo_delete(arguments: dict[str, object]) -> tuple[str, ...]:
    ids = _delete_ids(arguments)
    if not ids:
        raise ValueError("todo_delete requires id or ids")
    return ids


def _list(store: TodoStore, arguments: dict[str, object]) -> str:
    status_raw = arguments.get("status")
    status = None
    if status_raw is not None and status_raw != "all":
        status = parse_status(status_raw)
    due = _optional_bool(arguments.get("due"), "due")
    overdue = _optional_bool(arguments.get("overdue"), "overdue")
    items = store.list_todos(status=status, due=due, overdue=overdue)
    return json.dumps({"items": [item.as_dict() for item in items]}, ensure_ascii=False)


def _add(store: TodoStore, arguments: dict[str, object]) -> str:
    title = arguments.get("title")
    if not isinstance(title, str):
        raise ValueError("title must be a string")
    notes_raw = arguments.get("notes", "")
    if not isinstance(notes_raw, str):
        raise ValueError("notes must be a string")
    due_at = parse_due_at(arguments.get("due_at")) if "due_at" in arguments else None
    priority = parse_priority(arguments["priority"]) if "priority" in arguments else "normal"
    item = store.add(title, notes=notes_raw, due_at=due_at, priority=priority)
    return json.dumps(item.as_dict(), ensure_ascii=False)


def _update(store: TodoStore, arguments: dict[str, object]) -> str:
    todo_id = _require_id(arguments)
    title = arguments.get("title")
    notes = arguments.get("notes")
    status = parse_status(arguments["status"]) if "status" in arguments else None
    due_at: str | None | object = ...
    if "due_at" in arguments:
        due_at = parse_due_at(arguments.get("due_at"))
    priority = parse_priority(arguments["priority"]) if "priority" in arguments else None
    if title is not None and not isinstance(title, str):
        raise ValueError("title must be a string")
    if notes is not None and not isinstance(notes, str):
        raise ValueError("notes must be a string")
    item = store.update(
        todo_id,
        title=title if isinstance(title, str) else None,
        notes=notes if isinstance(notes, str) else None,
        status=status,
        due_at=due_at,
        priority=priority,
    )
    return json.dumps(item.as_dict(), ensure_ascii=False)


def _done(store: TodoStore, arguments: dict[str, object]) -> str:
    item = store.mark_done(_require_id(arguments))
    return json.dumps(item.as_dict(), ensure_ascii=False)


def _delete(store: TodoStore, arguments: dict[str, object]) -> str:
    deleted = store.delete(validate_todo_delete(arguments))
    return json.dumps({"deleted": list(deleted)}, ensure_ascii=False)


def _require_id(arguments: dict[str, object]) -> str:
    todo_id = arguments.get("id")
    if not isinstance(todo_id, str) or todo_id.strip() == "":
        raise ValueError("id must be a non-empty string")
    return todo_id


def _delete_ids(arguments: dict[str, object]) -> tuple[str, ...]:
    found: list[str] = []
    single = arguments.get("id")
    if isinstance(single, str) and single.strip():
        found.append(single)
    raw_ids = arguments.get("ids")
    if raw_ids is not None:
        if not isinstance(raw_ids, list):
            raise ValueError("ids must be an array of strings")
        typed_ids = cast(list[object], raw_ids)
        for item in typed_ids:
            if not isinstance(item, str) or item.strip() == "":
                raise ValueError("ids must be an array of strings")
            found.append(item)
    return tuple(found)


def _optional_bool(value: object, field: str) -> bool | None:
    if value is None:
        return None
    if not isinstance(value, bool):
        raise ValueError(f"{field} must be a boolean")
    return value
