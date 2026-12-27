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
from host_api.todos import TODO_TOOLS
from todo_store.api import TodoStore


def open_host_api(todo_path: Path | str) -> HostApi:
    return HostApi(TodoStore(todo_path))


__all__ = [
    "PRODUCTION_TOOLS",
    "SLOW_TOOL_SECONDS",
    "TEST_TOOLS",
    "TODO_TOOLS",
    "HostApi",
    "ToolExecution",
    "ToolSpec",
    "open_host_api",
]
