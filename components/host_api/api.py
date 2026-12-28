"""Public Host API."""

from __future__ import annotations

from pathlib import Path

from host_api.clock import (
    PRODUCTION_TOOLS,
    SLOW_TOOL_SECONDS,
    TEST_TOOLS,
    HostApi,
    ToolExecution,
    ToolSpec,
)
from host_api.keenable import (
    ENV_API_KEY,
    ENV_BASE_URL,
    ENV_TIMEOUT,
    FETCH_MAX_CHARS,
    KeenableFailure,
    reject_fetch_url,
    web_fetch,
    web_search,
)
from host_api.notes import NoteUndoConflict, NoteUndoNotFound, NoteWrite
from host_api.todos import TODO_TOOLS
from todo_store.api import TodoStore


def open_host_api(todo_path: Path | str) -> HostApi:
    return HostApi(TodoStore(todo_path))


__all__ = [
    "ENV_API_KEY",
    "ENV_BASE_URL",
    "ENV_TIMEOUT",
    "FETCH_MAX_CHARS",
    "PRODUCTION_TOOLS",
    "SLOW_TOOL_SECONDS",
    "TEST_TOOLS",
    "TODO_TOOLS",
    "HostApi",
    "KeenableFailure",
    "NoteUndoConflict",
    "NoteUndoNotFound",
    "NoteWrite",
    "ToolExecution",
    "ToolSpec",
    "open_host_api",
    "reject_fetch_url",
    "web_fetch",
    "web_search",
]
