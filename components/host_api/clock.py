"""Clock and Host tool implementations. MCP transport stays out of this module."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from host_api.docs import PDF_TIMEOUT_S, DocsLibrary
from host_api.keenable import web_fetch, web_search
from host_api.notes import NotesLibrary, NoteWrite
from host_api.paths import PathDenied
from host_api.todos import (
    TODO_TOOLS,
    execute_todo_tool,
    todo_tool_specs,
    validate_todo_delete,
)
from todo_store.api import TodoStore

LIBRARY_TOOLS: tuple[str, ...] = (
    "notes_list",
    "notes_search",
    "notes_read",
    "notes_create",
    "notes_update",
    "notes_delete",
    "doc_list",
    "doc_read_pages",
)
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
    "notes_list",
    "notes_search",
    "notes_read",
    "notes_create",
    "notes_update",
    "notes_delete",
    "doc_list",
    "doc_read_pages",
]
PRODUCTION_TOOLS: tuple[str, ...] = (
    ("current_datetime", "web_search", "web_fetch") + TODO_TOOLS + LIBRARY_TOOLS
)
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

    def __init__(
        self,
        todo_store: TodoStore,
        data_dir: Path | None = None,
        *,
        pdf_timeout_s: float = PDF_TIMEOUT_S,
    ) -> None:
        self._lock = threading.Lock()
        self._executions: list[ToolExecution] = []
        self._needs_approval_runs = 0
        self._slow_started = threading.Event()
        self._slow_cancel = threading.Event()
        self._todos = todo_store
        self._pending_writes: dict[str, NoteWrite] = {}
        self._notes = NotesLibrary(data_dir) if data_dir is not None else None
        self._docs = (
            DocsLibrary(data_dir, pdf_timeout_s=pdf_timeout_s) if data_dir is not None else None
        )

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
            ),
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
            ),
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
            ),
        ]
        for name, description, schema, requires_approval in todo_tool_specs():
            tools.append(
                ToolSpec(
                    name=name,
                    description=description,
                    input_schema=schema,
                    requires_approval=requires_approval,
                )
            )
        tools.extend(
            [
                ToolSpec(
                    name="notes_list",
                    description="List Markdown notes under data_dir/notes.",
                    input_schema={
                        "type": "object",
                        "properties": {},
                        "additionalProperties": False,
                    },
                    requires_approval=False,
                ),
                ToolSpec(
                    name="notes_search",
                    description="Search Markdown notes by substring.",
                    input_schema={
                        "type": "object",
                        "properties": {"query": {"type": "string"}},
                        "required": ["query"],
                        "additionalProperties": False,
                    },
                    requires_approval=False,
                ),
                ToolSpec(
                    name="notes_read",
                    description="Read one Markdown note by relative path.",
                    input_schema={
                        "type": "object",
                        "properties": {"path": {"type": "string"}},
                        "required": ["path"],
                        "additionalProperties": False,
                    },
                    requires_approval=False,
                ),
                ToolSpec(
                    name="notes_create",
                    description="Create a new Markdown note. Fails if the path already exists.",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "content": {"type": "string"},
                        },
                        "required": ["path", "content"],
                        "additionalProperties": False,
                    },
                    requires_approval=False,
                ),
                ToolSpec(
                    name="notes_update",
                    description="Overwrite an existing Markdown note. Requires Host approval.",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "content": {"type": "string"},
                        },
                        "required": ["path", "content"],
                        "additionalProperties": False,
                    },
                    requires_approval=True,
                ),
                ToolSpec(
                    name="notes_delete",
                    description="Delete an existing Markdown note. Requires Host approval.",
                    input_schema={
                        "type": "object",
                        "properties": {"path": {"type": "string"}},
                        "required": ["path"],
                        "additionalProperties": False,
                    },
                    requires_approval=True,
                ),
                ToolSpec(
                    name="doc_list",
                    description="List readable documents under data_dir/docs.",
                    input_schema={
                        "type": "object",
                        "properties": {},
                        "additionalProperties": False,
                    },
                    requires_approval=False,
                ),
                ToolSpec(
                    name="doc_read_pages",
                    description="Read a page range from a .md, .txt, or .pdf document.",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "start": {"type": "integer"},
                            "end": {"type": "integer"},
                        },
                        "required": ["path"],
                        "additionalProperties": False,
                    },
                    requires_approval=False,
                ),
            ]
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
        session_id: str | None = None,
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
        elif name in LIBRARY_TOOLS:
            text = self._execute_library(name, arguments, session_id=session_id or "local")
        else:
            raise ValueError(f"unknown tool: {name}")
        ended = time.monotonic()
        with self._lock:
            self._executions.append(
                ToolExecution(name=name, started_at=started, ended_at=ended, result_text=text)
            )
        return text

    def take_note_write(self, write_id: str) -> NoteWrite | None:
        with self._lock:
            return self._pending_writes.pop(write_id, None)

    def undo_note(self, session_id: str, write_id: str, operation_id: str) -> dict[str, object]:
        notes = self._require_notes()
        return notes.undo(session_id, write_id, operation_id)

    def profile_excerpt(self) -> str:
        if self._notes is None:
            return ""
        return self._notes.profile_excerpt()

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

    def _execute_library(
        self,
        name: str,
        arguments: dict[str, object],
        *,
        session_id: str,
    ) -> str:
        try:
            if name == "notes_list":
                return self._require_notes().list_notes()
            if name == "notes_search":
                query = arguments.get("query")
                if not isinstance(query, str):
                    raise PathDenied("bad query")
                return self._require_notes().search(query)
            if name == "notes_read":
                return self._require_notes().read(_require_str(arguments, "path"))
            if name == "notes_create":
                write = self._require_notes().create(
                    _require_str(arguments, "path"),
                    _require_str(arguments, "content"),
                    session_id=session_id,
                )
                with self._lock:
                    self._pending_writes[write.write_id] = write
                return json.dumps(
                    {
                        "write_id": write.write_id,
                        "path": write.path,
                        "summary": write.summary,
                        "sha256": write.sha256,
                    },
                    ensure_ascii=False,
                )
            if name == "notes_update":
                return self._require_notes().update(
                    _require_str(arguments, "path"),
                    _require_str(arguments, "content"),
                )
            if name == "notes_delete":
                return self._require_notes().delete(_require_str(arguments, "path"))
            if name == "doc_list":
                return self._require_docs().list_docs()
            if name == "doc_read_pages":
                start = _optional_int(arguments.get("start"), 1)
                end = _optional_int(arguments.get("end"), start)
                return self._require_docs().read_pages(_require_str(arguments, "path"), start, end)
        except PathDenied as exc:
            raise ValueError(str(exc)) from exc
        raise ValueError(f"unknown tool: {name}")

    def _require_notes(self) -> NotesLibrary:
        if self._notes is None:
            raise ValueError("data_dir is required")
        return self._notes

    def _require_docs(self) -> DocsLibrary:
        if self._docs is None:
            raise ValueError("data_dir is required")
        return self._docs


def _require_str(arguments: dict[str, object], key: str) -> str:
    value = arguments.get(key)
    if not isinstance(value, str) or value == "":
        raise PathDenied(f"bad {key}")
    return value


def _optional_int(value: object, default: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise PathDenied("bad page range")
    return value
