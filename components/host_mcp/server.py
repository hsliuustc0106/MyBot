"""Loopback Streamable HTTP MCP server with per-session bearer tokens."""

from __future__ import annotations

import json
import secrets
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import cast
from urllib.parse import urlparse

from control_store.api import (
    ControlStore,
    ControlStoreConflict,
    ControlStoreError,
    truncate_payload,
)
from host_api.api import HostApi, NoteWrite
from todo_store.api import TodoNotFound

LOOPBACK_HOST = "127.0.0.1"
MCP_PATH = "/mcp"
ApprovalListener = Callable[["ApprovalRequest"], None]
NoteWriteListener = Callable[[NoteWrite], None]
ProgressListener = Callable[["ToolProgress"], None]
JsonDict = dict[str, object]


@dataclass(frozen=True)
class ApprovalRequest:
    session_id: str
    invocation_id: str
    tool: str
    arguments: dict[str, object]


@dataclass(frozen=True)
class ToolProgress:
    session_id: str
    invocation_id: str
    tool: str
    status: str
    elapsed_ms: int | None = None
    summary: str | None = None


@dataclass
class Invocation:
    invocation_id: str
    session_id: str
    tool: str
    arguments: dict[str, object]
    status: str
    cancel_event: threading.Event = field(default_factory=threading.Event)
    result_text: str | None = None
    jsonrpc_id: object | None = None


class HostMcpServer:
    """Sole tool authority. Tokens live only in process memory."""

    def __init__(
        self,
        store: ControlStore,
        host_api: HostApi,
        *,
        test_tools: bool = False,
        host: str = LOOPBACK_HOST,
        port: int = 0,
    ) -> None:
        if host != LOOPBACK_HOST:
            raise ValueError("host_mcp 只能绑定 127.0.0.1")
        self._store = store
        self._api = host_api
        self._test_tools = test_tools
        self._host = host
        self._lock = threading.Lock()
        self._tokens: dict[str, str] = {}
        self._session_tokens: dict[str, str] = {}
        self._mcp_sessions: dict[str, str] = {}
        self._invocations: dict[str, Invocation] = {}
        self._session_order: dict[str, list[str]] = {}
        self._listeners: list[ApprovalListener] = []
        self._note_listeners: list[NoteWriteListener] = []
        self._progress_listeners: list[ProgressListener] = []
        self._resolve_lock = threading.Lock()
        self._port = port
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.url = ""

    @property
    def api(self) -> HostApi:
        return self._api

    @property
    def test_tools(self) -> bool:
        return self._test_tools

    def start(self) -> str:
        handler = _make_handler(self)
        self._httpd = ThreadingHTTPServer((self._host, self._port), handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        bound = self._httpd.server_address
        port = int(bound[1])
        self.url = f"http://{LOOPBACK_HOST}:{port}{MCP_PATH}"
        return self.url

    def stop(self) -> None:
        with self._lock:
            sessions = list(self._session_tokens)
        for session_id in sessions:
            self.revoke_session(session_id, converge_status="cancelled")
        httpd = self._httpd
        thread = self._thread
        self._httpd = None
        self._thread = None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        if thread is not None:
            thread.join(timeout=2)

    def subscribe_approval(self, listener: ApprovalListener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def subscribe_note_written(self, listener: NoteWriteListener) -> None:
        with self._lock:
            self._note_listeners.append(listener)

    def undo_note(self, session_id: str, write_id: str, operation_id: str) -> dict[str, object]:
        return self._api.undo_note(session_id, write_id, operation_id)

    def subscribe_progress(self, listener: ProgressListener) -> None:
        with self._lock:
            self._progress_listeners.append(listener)

    def _emit_progress(self, event: ToolProgress) -> None:
        with self._lock:
            listeners = list(self._progress_listeners)
        for listener in listeners:
            try:
                listener(event)
            except Exception:
                continue

    def issue_token(self, session_id: str) -> str:
        self.revoke_session(session_id, converge_status=None)
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._tokens[token] = session_id
            self._session_tokens[session_id] = token
        return token

    def current_token(self, session_id: str) -> str | None:
        with self._lock:
            return self._session_tokens.get(session_id)

    def mcp_servers_for(self, session_id: str) -> list[dict[str, object]]:
        token = self.issue_token(session_id)
        return [
            {
                "type": "http",
                "name": "host",
                "url": self.url,
                "headers": [{"name": "Authorization", "value": f"Bearer {token}"}],
            }
        ]

    def revoke_session(self, session_id: str, *, converge_status: str | None = "cancelled") -> None:
        with self._lock:
            token = self._session_tokens.pop(session_id, None)
            if token is not None:
                self._tokens.pop(token, None)
            stale = [key for key, value in self._mcp_sessions.items() if value == session_id]
            for key in stale:
                self._mcp_sessions.pop(key, None)
            invocations = [
                item for item in self._invocations.values() if item.session_id == session_id
            ]
        for item in invocations:
            if item.status in {"running", "pending_approval"}:
                self._finish_invocation(item, "cancelled")
        if converge_status is not None:
            self._store.converge_pending_approvals(session_id, converge_status)

    def drop_mcp_session(self, mcp_session_id: str) -> None:
        with self._lock:
            self._mcp_sessions.pop(mcp_session_id, None)

    def session_for_token(self, token: str) -> str | None:
        with self._lock:
            return self._tokens.get(token)

    def list_tool_names(self) -> tuple[str, ...]:
        return self._api.tool_names(test_tools=self._test_tools)

    def invocation(self, invocation_id: str) -> Invocation | None:
        with self._lock:
            return self._invocations.get(invocation_id)

    def session_invocations(self, session_id: str) -> tuple[Invocation, ...]:
        with self._lock:
            ids = list(self._session_order.get(session_id, ()))
            return tuple(self._invocations[item] for item in ids if item in self._invocations)

    def cancel_invocation(self, invocation_id: str, *, status: str = "cancelled") -> None:
        with self._lock:
            item = self._invocations.get(invocation_id)
        if item is None:
            return
        if item.status in {"completed", "cancelled", "timed_out", "unknown", "denied", "approved"}:
            return
        self._finish_invocation(item, status)

    def cancel_session_invocations(self, session_id: str, *, status: str = "cancelled") -> None:
        for item in self.session_invocations(session_id):
            if item.status in {"running", "pending_approval"}:
                self._finish_invocation(item, status)

    def mark_session_unknown(self, session_id: str) -> None:
        self.cancel_session_invocations(session_id, status="unknown")
        self._store.converge_pending_approvals(session_id, "unknown")

    def resolve_approval(
        self,
        session_id: str,
        invocation_id: str,
        decision: str,
        operation_id: str,
    ) -> dict[str, object]:
        payload = json.dumps(
            {
                "session_id": session_id,
                "invocation_id": invocation_id,
                "decision": decision,
            },
            sort_keys=True,
        )
        with self._resolve_lock:
            existing = self._store.find_approval_by_operation(operation_id)
            if existing is not None:
                if existing.resolve_payload != payload:
                    raise ApprovalConflict()
                loaded = json.loads(existing.resolve_result or "{}")
                if isinstance(loaded, dict):
                    return cast(dict[str, object], loaded)
                return {"status": existing.status}
            row = self._store.get_approval(invocation_id)
            if row is None or row.session_id != session_id:
                raise ApprovalNotFound()
            if row.status != "pending_approval":
                raise ApprovalRejected("approval is no longer pending")
            item = self.invocation(invocation_id)
            if item is not None and item.status != "pending_approval":
                raise ApprovalRejected("approval is no longer pending")
            if decision not in {"approve", "deny"}:
                raise ApprovalRejected("decision must be approve or deny")
            try:
                claimed = self._store.claim_approval_resolution(
                    invocation_id, operation_id, payload
                )
            except ControlStoreConflict as exc:
                raise ApprovalConflict() from exc
            except ControlStoreError as exc:
                raise ApprovalRejected(str(exc)) from exc
            if claimed.resolve_result:
                loaded = json.loads(claimed.resolve_result)
                if isinstance(loaded, dict):
                    return cast(dict[str, object], loaded)
            if decision == "deny":
                result_text = "denied"
                terminal = "denied"
            else:
                arguments = json.loads(row.arguments)
                typed_args = _as_object_dict(arguments)
                try:
                    result_text = truncate_payload(
                        self._api.execute(
                            row.tool,
                            typed_args,
                            test_tools=self._test_tools,
                            session_id=session_id,
                        )
                    )
                    terminal = "completed"
                except Exception as exc:
                    result_text = truncate_payload(_approval_failure_text(exc))
                    terminal = "failed"
            result: dict[str, object] = {
                "session_id": session_id,
                "invocation_id": invocation_id,
                "decision": decision,
                "status": terminal,
                "result_text": result_text,
            }
            self._store.mark_approval_terminal(
                invocation_id,
                terminal,
                result_text=result_text,
                resolve_operation_id=operation_id,
                resolve_payload=payload,
                resolve_result=json.dumps(result, sort_keys=True),
            )
            if item is not None:
                item.status = terminal
                item.result_text = result_text
            return result

    def store_resolve_result(self, invocation_id: str, result: dict[str, object]) -> None:
        self._store.update_approval_resolve_result(
            invocation_id, json.dumps(result, sort_keys=True)
        )

    def handle_rpc(
        self,
        session_id: str,
        payload: JsonDict,
        mcp_session_id: str | None,
    ) -> tuple[int, JsonDict | None, str | None]:
        method = payload.get("method")
        request_id = payload.get("id")
        params = payload.get("params")
        typed_params = _as_object_dict(params)
        if method == "initialize":
            new_id = uuid.uuid4().hex
            with self._lock:
                self._mcp_sessions[new_id] = session_id
            version = typed_params.get("protocolVersion")
            protocol = version if isinstance(version, str) and version else "2024-11-05"
            result = {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "protocolVersion": protocol,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "host", "version": "0.1.0"},
                },
            }
            return 200, result, new_id
        if mcp_session_id is None or not self._mcp_session_ok(mcp_session_id, session_id):
            return 404, None, None
        if method == "notifications/initialized":
            return 202, None, mcp_session_id
        if method == "notifications/cancelled":
            self.on_cancelled(session_id, typed_params)
            return 202, None, mcp_session_id
        if method == "ping":
            return 200, {"jsonrpc": "2.0", "id": request_id, "result": {}}, mcp_session_id
        if method == "tools/list":
            tools: list[dict[str, object]] = []
            for spec in self._api.list_tools(test_tools=self._test_tools):
                tools.append(
                    {
                        "name": spec.name,
                        "description": spec.description,
                        "inputSchema": spec.input_schema,
                    }
                )
            return (
                200,
                {"jsonrpc": "2.0", "id": request_id, "result": {"tools": tools}},
                mcp_session_id,
            )
        if method == "tools/call":
            return self._call_tool(session_id, request_id, typed_params, mcp_session_id)
        if request_id is None:
            return 202, None, mcp_session_id
        return (
            200,
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32601, "message": "method not found"},
            },
            mcp_session_id,
        )

    def _mcp_session_ok(self, mcp_session_id: str, session_id: str) -> bool:
        with self._lock:
            return self._mcp_sessions.get(mcp_session_id) == session_id

    def _call_tool(
        self,
        session_id: str,
        request_id: object,
        params: dict[str, object],
        mcp_session_id: str,
    ) -> tuple[int, JsonDict | None, str | None]:
        name = params.get("name")
        arguments = _as_object_dict(params.get("arguments"))
        known = self._api.tool_names(test_tools=self._test_tools)
        if not isinstance(name, str) or name not in known:
            return (
                200,
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "content": [{"type": "text", "text": "unknown tool"}],
                        "isError": True,
                    },
                },
                mcp_session_id,
            )
        invocation_id = str(uuid.uuid4())
        item = Invocation(
            invocation_id=invocation_id,
            session_id=session_id,
            tool=name,
            arguments=arguments,
            status="running",
            jsonrpc_id=request_id,
        )
        with self._lock:
            self._invocations[invocation_id] = item
            self._session_order.setdefault(session_id, []).append(invocation_id)
        try:
            self._api.validate_call(name, arguments, test_tools=self._test_tools)
        except Exception as exc:
            item.status = "completed"
            return (
                200,
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "content": [{"type": "text", "text": str(exc)}],
                        "isError": True,
                    },
                },
                mcp_session_id,
            )
        started = time.monotonic()
        self._emit_progress(
            ToolProgress(
                session_id=session_id,
                invocation_id=invocation_id,
                tool=name,
                status="running",
            )
        )
        if self._api.requires_approval(name, test_tools=self._test_tools):
            self._store.insert_approval(
                invocation_id,
                session_id,
                name,
                json.dumps(arguments, sort_keys=True),
            )
            item.status = "pending_approval"
            request = ApprovalRequest(
                session_id=session_id,
                invocation_id=invocation_id,
                tool=name,
                arguments=arguments,
            )
            with self._lock:
                listeners = list(self._listeners)
            for listener in listeners:
                listener(request)
            self._emit_progress(
                ToolProgress(
                    session_id=session_id,
                    invocation_id=invocation_id,
                    tool=name,
                    status="pending_approval",
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )
            body = {
                "status": "pending_approval",
                "invocation_id": invocation_id,
            }
            return (
                200,
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(body)}],
                        "structuredContent": body,
                    },
                },
                mcp_session_id,
            )
        try:
            text = self._api.execute(
                name,
                arguments,
                test_tools=self._test_tools,
                cancel_event=item.cancel_event,
                session_id=session_id,
            )
            written = _note_write_from_result(self._api, name, text)
            if written is not None:
                with self._lock:
                    listeners = list(self._note_listeners)
                for listener in listeners:
                    listener(written)
        except Exception as exc:
            item.status = "completed"
            self._emit_progress(
                ToolProgress(
                    session_id=session_id,
                    invocation_id=invocation_id,
                    tool=name,
                    status="failed",
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                    summary=str(exc)[:200],
                )
            )
            return (
                200,
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "content": [{"type": "text", "text": str(exc)}],
                        "isError": True,
                    },
                },
                mcp_session_id,
            )
        if item.cancel_event.is_set() or item.status in {"cancelled", "timed_out", "unknown"}:
            item.status = item.status if item.status != "running" else "cancelled"
            self._emit_progress(
                ToolProgress(
                    session_id=session_id,
                    invocation_id=invocation_id,
                    tool=name,
                    status=item.status,
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
            )
            return (
                200,
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "content": [{"type": "text", "text": "cancelled"}],
                        "isError": True,
                    },
                },
                mcp_session_id,
            )
        item.status = "completed"
        capped = truncate_payload(text)
        item.result_text = capped
        self._emit_progress(
            ToolProgress(
                session_id=session_id,
                invocation_id=invocation_id,
                tool=name,
                status="completed",
                elapsed_ms=int((time.monotonic() - started) * 1000),
                summary=capped[:200],
            )
        )
        return (
            200,
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {"content": [{"type": "text", "text": capped}]},
            },
            mcp_session_id,
        )

    def on_cancelled(self, session_id: str, params: dict[str, object]) -> None:
        request_id = params.get("requestId")
        reason = params.get("reason")
        timed_out = isinstance(reason, str) and "time" in reason.lower()
        status = "timed_out" if timed_out else "cancelled"
        with self._lock:
            matches = [
                item
                for item in self._invocations.values()
                if item.session_id == session_id
                and item.status in {"running", "pending_approval"}
                and (request_id is None or item.jsonrpc_id == request_id)
            ]
        if not matches:
            running = [
                item
                for item in self.session_invocations(session_id)
                if item.status in {"running", "pending_approval"}
            ]
            matches = running[-1:] if running else []
        for item in matches:
            self._finish_invocation(item, status)

    def _finish_invocation(self, item: Invocation, status: str) -> None:
        item.cancel_event.set()
        item.status = status
        row = self._store.get_approval(item.invocation_id)
        if row is not None and row.status == "pending_approval":
            mapped = status if status in {"cancelled", "timed_out", "unknown"} else "cancelled"
            self._store.mark_approval_terminal(item.invocation_id, mapped)

    def authorize(self, authorization: str | None) -> str | None:
        if authorization is None or not authorization.startswith("Bearer "):
            return None
        token = authorization[len("Bearer ") :]
        if token == "":
            return None
        return self.session_for_token(token)


class ApprovalConflict(Exception):
    pass


class ApprovalNotFound(Exception):
    pass


class ApprovalRejected(Exception):
    pass


def _approval_failure_text(exc: BaseException) -> str:
    if isinstance(exc, TodoNotFound):
        return f"todo not found: {exc.todo_id}"
    return "internal error"


def _note_write_from_result(api: HostApi, name: str, text: str) -> NoteWrite | None:
    if name != "notes_create":
        return None
    try:
        loaded = json.loads(text)
    except json.JSONDecodeError:
        return None
    typed = _as_object_dict(cast(object, loaded))
    write_id = typed.get("write_id")
    if not isinstance(write_id, str) or write_id == "":
        return None
    return api.take_note_write(write_id)


def _as_object_dict(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        return {}
    typed = cast(dict[object, object], value)
    result: dict[str, object] = {}
    for key, item in typed.items():
        if isinstance(key, str):
            result[key] = item
    return result


def _make_handler(server: HostMcpServer) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            del format, args

        def do_GET(self) -> None:
            self._reject_or_method()

        def do_DELETE(self) -> None:
            session_id = server.authorize(self.headers.get("Authorization"))
            if session_id is None:
                self._send(404, b"")
                return
            mcp_session_id = self.headers.get("Mcp-Session-Id")
            if mcp_session_id:
                server.drop_mcp_session(mcp_session_id)
            self._send(200, b"")

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != MCP_PATH:
                self._send(404, b"")
                return
            session_id = server.authorize(self.headers.get("Authorization"))
            if session_id is None:
                self._send(404, b"")
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send(400, b"")
                return
            raw = self.rfile.read(length)
            try:
                loaded = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send(400, b"")
                return
            if not isinstance(loaded, dict):
                self._send(400, b"")
                return
            payload = _as_object_dict(cast(object, loaded))
            mcp_session_id = self.headers.get("Mcp-Session-Id")
            try:
                status, body, new_session = server.handle_rpc(session_id, payload, mcp_session_id)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                request_id = payload.get("id")
                server.on_cancelled(session_id, {"requestId": request_id})
                return
            if status == 404:
                self._send(404, b"")
                return
            if body is None:
                self._send(status, b"", mcp_session=new_session)
                return
            encoded = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self._send(status, encoded, content_type="application/json", mcp_session=new_session)

        def _reject_or_method(self) -> None:
            session_id = server.authorize(self.headers.get("Authorization"))
            if session_id is None:
                self._send(404, b"")
                return
            self._send(405, b"")

        def _send(
            self,
            status: int,
            body: bytes,
            *,
            content_type: str = "text/plain",
            mcp_session: str | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if mcp_session is not None:
                self.send_header("Mcp-Session-Id", mcp_session)
            self.end_headers()
            if body:
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    return

    return Handler
