"""Clock and Host tool implementations. MCP transport stays out of this module."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from host_api.keenable import web_fetch, web_search
from host_api.todos import (
    TODO_TOOLS,
    execute_todo_tool,
    todo_tool_specs,
    validate_todo_delete,
)
from todo_store.api import TodoStore

ToolName = Literal[
    "current_datetime",
    "web_search",
    "web_fetch",
    "needs_approval",
    "slow_tool",
    "todo_list",
    "todo_add",
    "todo_update",
    "todo_done",
    "todo_delete",
]
PRODUCTION_TOOLS: tuple[str, ...] = ("current_datetime", "web_search", "web_fetch") + TODO_TOOLS
TEST_TOOLS: tuple[str, ...] = ("needs_approval", "slow_tool")
SLOW_TOOL_SECONDS = 70.0


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, object]
    requires_approval: bool


@dataclass(frozen=True)
class ToolExecution:
    name: str
    started_at: float
    ended_at: float
    result_text: str


class HostApi:
    """Sole implementation of Host tools. Callers do not reimplement the clock."""

    def __init__(self, todo_store: TodoStore) -> None:
        self._lock = threading.Lock()
        self._executions: list[ToolExecution] = []
        self._needs_approval_runs = 0
        self._slow_started = threading.Event()
        self._slow_cancel = threading.Event()
        self._todos = todo_store

    @property
    def todos(self) -> TodoStore:
        return self._todos

    def current_datetime(self, timezone: str | None = None) -> str:
        if timezone is None or timezone == "":
            moment = datetime.now(UTC)
            return moment.isoformat()
        try:
            zone = ZoneInfo(timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"unknown timezone: {timezone}") from exc
        return datetime.now(zone).isoformat()

    def tool_names(self, *, test_tools: bool) -> tuple[str, ...]:
        if test_tools:
            return PRODUCTION_TOOLS + TEST_TOOLS
        return PRODUCTION_TOOLS

    def list_tools(self, *, test_tools: bool) -> tuple[ToolSpec, ...]:
        tools = [
            ToolSpec(
                name="current_datetime",
                description="Return the current date and time. Optional IANA timezone.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "timezone": {
                            "type": "string",
                            "description": "IANA timezone name, for example Asia/Shanghai.",
                        }
                    },
                    "additionalProperties": False,
                },
                requires_approval=False,
            )
        ]
        tools.append(
            ToolSpec(
                name="web_search",
                description=(
                    "Search the public web. Optional site, published_after, "
                    "published_before, and max_results."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Search query."},
                        "site": {"type": "string", "description": "Restrict results to one site."},
                        "published_after": {
                            "type": "string",
                            "description": "Keep pages published at or after this time.",
                        },
                        "published_before": {
                            "type": "string",
                            "description": "Keep pages published at or before this time.",
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Maximum results, from 1 to 10.",
                        },
                    },
                    "required": ["query"],
                    "additionalProperties": False,
                },
                requires_approval=False,
            )
        )
        tools.append(
            ToolSpec(
                name="web_fetch",
                description="Fetch a public http or https URL and return extracted Markdown.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "Public http or https URL to fetch.",
                        }
                    },
                    "required": ["url"],
                    "additionalProperties": False,
                },
                requires_approval=False,
            )
        )
        for name, description, schema, requires_approval in todo_tool_specs():
            tools.append(
                ToolSpec(
                    name=name,
                    description=description,
                    input_schema=schema,
                    requires_approval=requires_approval,
                )
            )
        if test_tools:
            tools.append(
                ToolSpec(
                    name="needs_approval",
                    description="Test-only tool that requires Host approval before it runs.",
                    input_schema={
                        "type": "object",
                        "properties": {"note": {"type": "string"}},
                        "additionalProperties": False,
                    },
                    requires_approval=True,
                )
            )
            tools.append(
                ToolSpec(
                    name="slow_tool",
                    description="Test-only tool that waits until cancelled or 70 seconds.",
                    input_schema={
                        "type": "object",
                        "properties": {},
                        "additionalProperties": False,
                    },
                    requires_approval=False,
                )
            )
        return tuple(tools)

    def requires_approval(self, name: str, *, test_tools: bool) -> bool:
        for spec in self.list_tools(test_tools=test_tools):
            if spec.name == name:
                return spec.requires_approval
        return False

    def validate_call(
        self,
        name: str,
        arguments: dict[str, object],
        *,
        test_tools: bool,
    ) -> None:
        if name not in self.tool_names(test_tools=test_tools):
            raise ValueError(f"unknown tool: {name}")
        if name == "todo_delete":
            validate_todo_delete(arguments)

    def execute(
        self,
        name: str,
        arguments: dict[str, object],
        *,
        test_tools: bool,
        cancel_event: threading.Event | None = None,
    ) -> str:
        if name not in self.tool_names(test_tools=test_tools):
            raise ValueError(f"unknown tool: {name}")
        started = time.monotonic()
        if name == "current_datetime":
            timezone = arguments.get("timezone")
            text = self.current_datetime(timezone if isinstance(timezone, str) else None)
        elif name == "web_search":
            text = web_search(arguments)
        elif name == "web_fetch":
            text = web_fetch(arguments)
        elif name in TODO_TOOLS:
            if name == "todo_delete":
                validate_todo_delete(arguments)
            text = execute_todo_tool(self._todos, name, arguments)
        elif name == "needs_approval":
            note = arguments.get("note")
            suffix = note if isinstance(note, str) and note else "ok"
            with self._lock:
                self._needs_approval_runs += 1
                count = self._needs_approval_runs
            text = f"approved:{suffix}:{count}"
        elif name == "slow_tool":
            self._slow_started.set()
            waiter = cancel_event if cancel_event is not None else self._slow_cancel
            finished = waiter.wait(SLOW_TOOL_SECONDS)
            text = "slow_tool:cancelled" if finished else "slow_tool:done"
        else:
            raise ValueError(f"unknown tool: {name}")
        ended = time.monotonic()
        with self._lock:
            self._executions.append(
                ToolExecution(name=name, started_at=started, ended_at=ended, result_text=text)
            )
        return text

    def executions(self) -> tuple[ToolExecution, ...]:
        with self._lock:
            return tuple(self._executions)

    def execution_count(self, name: str | None = None) -> int:
        with self._lock:
            if name is None:
                return len(self._executions)
            return sum(1 for item in self._executions if item.name == name)

    def needs_approval_runs(self) -> int:
        with self._lock:
            return self._needs_approval_runs

    def wait_for_slow_start(self, timeout: float = 5.0) -> bool:
        return self._slow_started.wait(timeout)

    def reset_slow_flags(self) -> None:
        self._slow_started.clear()
        self._slow_cancel.clear()
