"""Local CHAT-C1 WebSocket and HTTP server bound to 127.0.0.1."""

from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import os
import secrets
from collections.abc import Mapping
from pathlib import Path
from typing import cast
from urllib.parse import parse_qs, unquote, urlparse

from contracts.generated.python.chat_c1 import PROTOCOL
from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.datastructures import Headers
from websockets.http11 import Request, Response
from websockets.typing import Origin

from control_store.api import (
    ControlStoreBusy,
    ControlStoreConflict,
    ControlStoreError,
    ControlStoreNotFound,
    MessageRecord,
    OperationRecord,
    payload_exceeds_limit,
)
from harness.api import HarnessError
from session_manager.api import SessionEvent, SessionManager, client_error_message
from todo_store.api import TodoQuery, TodoStatus, TodoStoreError, parse_status

JsonObject = dict[str, object]
LOOPBACK_HOST = "127.0.0.1"
LOGGER = logging.getLogger("gateway_local")
_REPO_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_STATIC_DIR = _REPO_ROOT / "tmp" / "web-ui"
_STATIC_MIME = {
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".ico": "image/x-icon",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
    ".woff2": "font/woff2",
}


class GatewayLocal:
    """Serve CHAT-C1 on loopback and fan session events out to opened clients."""

    def __init__(
        self,
        manager: SessionManager,
        *,
        token: str,
        host: str = LOOPBACK_HOST,
        port: int = 0,
        static_dir: Path | None = None,
        todos: TodoQuery | None = None,
    ) -> None:
        if host != LOOPBACK_HOST:
            raise ValueError("gateway_local 只能绑定 127.0.0.1")
        self._manager = manager
        self._token = token
        self._host = host
        self._port = port
        self._static_dir = _resolve_static_dir(static_dir)
        self._todos = todos
        self._server: Server | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._clients: dict[ServerConnection, str | None] = {}
        self._features: dict[ServerConnection, frozenset[str]] = {}
        self.url = ""
        self.http_url = ""
        self._listen_port_value: int | None = None
        manager.subscribe(self._on_session_event)

    def _todo_query_response(self, request: Request, path: str) -> Response:
        if self._todos is None:
            return _http_response(404, "Not Found", b"not found", "text/plain; charset=utf-8")
        token = _http_token(request)
        if not _token_matches(token, self._token):
            return _http_response(
                401,
                "Unauthorized",
                b'{"error":"UNAUTHORIZED"}',
                "application/json; charset=utf-8",
            )
        query = parse_qs(urlparse(request.path).query)
        try:
            if path == "/todos/due":
                overdue_only = _query_flag(query, "overdue") is True
                items = self._todos.list_due(overdue_only=overdue_only)
            else:
                status_raw = _query_first(query, "status")
                status: TodoStatus | None = None
                if status_raw is not None and status_raw != "all":
                    status = parse_status(status_raw)
                items = self._todos.list_todos(
                    status=status,
                    due=_query_flag(query, "due"),
                    overdue=_query_flag(query, "overdue"),
                )
        except TodoStoreError as exc:
            payload = json.dumps({"error": "INVALID", "message": exc.message}).encode("utf-8")
            return _http_response(400, "Bad Request", payload, "application/json; charset=utf-8")
        body = json.dumps(
            {"items": [item.as_dict() for item in items]},
            ensure_ascii=False,
        ).encode("utf-8")
        return _http_response(200, "OK", body, "application/json; charset=utf-8")

    @property
    def manager(self) -> SessionManager:
        return self._manager

    async def start(self, *, recover: bool = True) -> str:
        self._loop = asyncio.get_running_loop()
        self._manager.start(recover=recover)
        self._server = await serve(
            self._on_client,
            self._host,
            self._port,
            origins=None,
            process_request=self._process_request,
        )
        sockets = self._server.sockets
        if not sockets:
            raise RuntimeError("gateway_local 没有监听套接字")
        bound = sockets[0].getsockname()
        port = int(bound[1])
        self._listen_port_value = port
        self.url = f"ws://{LOOPBACK_HOST}:{port}"
        self.http_url = f"http://{LOOPBACK_HOST}:{port}"
        return self.url

    def _listen_port(self) -> int | None:
        if self._listen_port_value is not None:
            return self._listen_port_value
        if self._server is None or not self._server.sockets:
            return None
        bound = self._server.sockets[0].getsockname()
        return int(bound[1])

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        self._manager.close()

    def _process_request(self, connection: ServerConnection, request: Request) -> Response | None:
        del connection
        path = request.path.split("?", maxsplit=1)[0]
        if path == "/health":
            body = b'{"status":"ok"}'
            headers = Headers(
                [
                    ("Content-Type", "application/json"),
                    ("Content-Length", str(len(body))),
                ]
            )
            return Response(200, "OK", headers, body)
        if path in {"/todos", "/todos/due"}:
            return self._todo_query_response(request, path)
        upgrade = request.headers.get("Upgrade", "")
        if upgrade.lower() == "websocket":
            origin = request.headers.get("Origin")
            port = self._listen_port()
            if port is None or not origin_is_allowed(origin, port=port):
                return _http_response(
                    403,
                    "Forbidden",
                    b"forbidden origin",
                    "text/plain; charset=utf-8",
                )
            return None
        return _static_response(self._static_dir, path)

    async def _on_client(self, websocket: ServerConnection) -> None:
        self._clients[websocket] = None
        try:
            async for raw in websocket:
                if not isinstance(raw, str):
                    continue
                await self._handle_frame(websocket, raw)
        finally:
            self._clients.pop(websocket, None)
            self._features.pop(websocket, None)

    async def _handle_frame(self, websocket: ServerConnection, raw: str) -> None:
        try:
            loaded = json.loads(raw)
        except json.JSONDecodeError:
            return
        if not isinstance(loaded, dict):
            return
        request = cast(JsonObject, loaded)
        request_id = request.get("id")
        method = request.get("method")
        params = request.get("params")
        if not isinstance(request_id, str) or not isinstance(method, str):
            return
        if not isinstance(params, dict):
            await self._send_error(websocket, request_id, "INVALID", "params must be object")
            return
        typed_params = cast(JsonObject, params)
        opened = self._clients.get(websocket)
        if method == "session.open":
            await self._open_session(websocket, request_id, typed_params)
            return
        if opened is None:
            await self._send_error(websocket, request_id, "UNAUTHORIZED", "session.open required")
            return
        await self._dispatch(websocket, request_id, method, typed_params, opened)

    async def _open_session(
        self,
        websocket: ServerConnection,
        request_id: str,
        params: JsonObject,
    ) -> None:
        token = params.get("token")
        protocol = params.get("protocol")
        if not _token_matches(token, self._token):
            await self._send_error(websocket, request_id, "UNAUTHORIZED", "bad token")
            return
        if protocol != PROTOCOL:
            await self._send_error(websocket, request_id, "INVALID", "unsupported protocol")
            return
        requested = params.get("session_id")
        session_id = requested if isinstance(requested, str) and requested else None
        try:
            opened = self._manager.open_session(session_id)
        except HarnessError as exc:
            await self._send_error(websocket, request_id, _harness_error_code(exc), exc.message)
            return
        except Exception:
            LOGGER.exception("session.open failed")
            await self._send_error(websocket, request_id, "INTERNAL", "internal error")
            return
        self._clients[websocket] = opened
        requested = params.get("features")
        negotiated: list[str] = []
        if isinstance(requested, list):
            if "host.approval" in requested:
                negotiated.append("host.approval")
            if "note.undo" in requested:
                negotiated.append("note.undo")
        self._features[websocket] = frozenset(negotiated)
        await self._send_json(
            websocket,
            {
                "id": request_id,
                "result": {
                    "protocol": PROTOCOL,
                    "session_id": opened,
                    "features": negotiated,
                },
            },
        )

    async def _dispatch(
        self,
        websocket: ServerConnection,
        request_id: str,
        method: str,
        params: JsonObject,
        opened_session: str,
    ) -> None:
        session_id = params.get("session_id")
        if session_id != opened_session:
            await self._send_error(websocket, request_id, "NOT_FOUND", "unknown session")
            return
        try:
            if method == "message.list":
                messages = [
                    _message_payload(item) for item in self._manager.list_messages(opened_session)
                ]
                await self._send_result(
                    websocket,
                    request_id,
                    {"session_id": opened_session, "messages": messages},
                )
                return
            if method == "message.send":
                await self._send_message(websocket, request_id, params, opened_session)
                return
            if method == "reply.stop":
                run_id = params.get("run_id")
                stopped = await asyncio.to_thread(
                    self._manager.stop,
                    opened_session,
                    run_id if isinstance(run_id, str) else None,
                )
                await self._send_result(
                    websocket,
                    request_id,
                    {
                        "session_id": opened_session,
                        "run_id": stopped.run_id,
                        "status": stopped.status,
                    },
                )
                return
            if method == "operation.get":
                operation_id = params.get("operation_id")
                if not isinstance(operation_id, str) or operation_id == "":
                    await self._send_error(websocket, request_id, "INVALID", "bad operation_id")
                    return
                record = self._manager.get_operation(opened_session, operation_id)
                await self._send_result(websocket, request_id, _operation_payload(record))
                return
            if method == "state.sync":
                snapshot = self._manager.sync_state(opened_session)
                await self._send_result(
                    websocket,
                    request_id,
                    {
                        "session_id": snapshot.session_id,
                        "state": snapshot.state,
                        "active_run": snapshot.active_run,
                        "last_message_id": snapshot.last_message_id,
                    },
                )
                return
            if method in {"approval.list", "approval.resolve"}:
                features = self._features.get(websocket, frozenset())
                if "host.approval" not in features:
                    await self._send_error(
                        websocket, request_id, "INVALID", "host.approval required"
                    )
                    return
                if method == "approval.list":
                    approvals = list(self._manager.list_approvals(opened_session))
                    await self._send_result(
                        websocket,
                        request_id,
                        {"session_id": opened_session, "approvals": approvals},
                    )
                    return
                invocation_id = params.get("invocation_id")
                decision = params.get("decision")
                operation_id = params.get("operation_id")
                if (
                    not isinstance(invocation_id, str)
                    or invocation_id == ""
                    or not isinstance(decision, str)
                    or decision not in {"approve", "deny"}
                    or not isinstance(operation_id, str)
                    or operation_id == ""
                ):
                    await self._send_error(websocket, request_id, "INVALID", "bad approval.resolve")
                    return
                resolved = await asyncio.to_thread(
                    self._manager.resolve_approval,
                    opened_session,
                    invocation_id,
                    decision,
                    operation_id,
                )
                await self._send_result(websocket, request_id, resolved)
                return
            if method == "note.undo":
                features = self._features.get(websocket, frozenset())
                if "note.undo" not in features:
                    await self._send_error(websocket, request_id, "INVALID", "note.undo required")
                    return
                write_id = params.get("write_id")
                operation_id = params.get("operation_id")
                if (
                    not isinstance(write_id, str)
                    or write_id == ""
                    or not isinstance(operation_id, str)
                    or operation_id == ""
                ):
                    await self._send_error(websocket, request_id, "INVALID", "bad note.undo")
                    return
                undone = await asyncio.to_thread(
                    self._manager.undo_note,
                    opened_session,
                    write_id,
                    operation_id,
                )
                await self._send_result(websocket, request_id, undone)
                return
            if method == "history.clear":
                operation_id = params.get("operation_id")
                self._manager.clear_history(
                    opened_session,
                    operation_id if isinstance(operation_id, str) else None,
                )
                await self._send_result(websocket, request_id, {"session_id": opened_session})
                return
        except ControlStoreBusy as exc:
            await self._send_error(websocket, request_id, "BUSY", exc.message)
            return
        except ControlStoreConflict as exc:
            await self._send_error(websocket, request_id, "CONFLICT", exc.message)
            return
        except ControlStoreNotFound as exc:
            await self._send_error(websocket, request_id, "NOT_FOUND", exc.message)
            return
        except ControlStoreError as exc:
            code = (
                exc.code
                if exc.code in {"BUSY", "CONFLICT", "NOT_FOUND", "INVALID"}
                else "UNAVAILABLE"
            )
            await self._send_error(websocket, request_id, code, exc.message)
            return
        except HarnessError as exc:
            await self._send_error(websocket, request_id, _harness_error_code(exc), exc.message)
            return
        except Exception:
            LOGGER.exception("request failed")
            await self._send_error(websocket, request_id, "INTERNAL", "internal error")
            return
        await self._send_error(websocket, request_id, "INVALID", "unknown method")

    async def _send_message(
        self,
        websocket: ServerConnection,
        request_id: str,
        params: JsonObject,
        session_id: str,
    ) -> None:
        operation_id = params.get("operation_id")
        text = params.get("text")
        if not isinstance(operation_id, str) or operation_id == "":
            await self._send_error(websocket, request_id, "INVALID", "bad operation_id")
            return
        if not isinstance(text, str) or text == "":
            await self._send_error(websocket, request_id, "INVALID", "bad text")
            return
        if payload_exceeds_limit(text):
            await self._send_error(websocket, request_id, "INVALID", "text exceeds byte limit")
            return
        accepted = self._manager.send(session_id, operation_id, text)
        await self._send_result(
            websocket,
            request_id,
            {
                "session_id": accepted.session_id,
                "operation_id": accepted.operation_id,
                "user_message_id": accepted.user_message_id,
                "run_id": accepted.run_id,
            },
        )

    def _on_session_event(self, event: SessionEvent) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        asyncio.run_coroutine_threadsafe(self._broadcast(event), loop)

    async def _broadcast(self, event: SessionEvent) -> None:
        frame: JsonObject = {"event": event.event, "params": event.params}
        stale: list[ServerConnection] = []
        for websocket, session_id in list(self._clients.items()):
            if session_id is None:
                continue
            if event.params.get("session_id") not in {None, session_id}:
                continue
            if event.event == "approval.requested":
                features = self._features.get(websocket, frozenset())
                if "host.approval" not in features:
                    continue
            if event.event == "note.written":
                features = self._features.get(websocket, frozenset())
                if "note.undo" not in features:
                    continue
            try:
                await self._send_json(websocket, frame)
            except Exception:
                stale.append(websocket)
        for websocket in stale:
            self._clients.pop(websocket, None)
            self._features.pop(websocket, None)

    async def _send_result(
        self,
        websocket: ServerConnection,
        request_id: str,
        result: Mapping[str, object],
    ) -> None:
        await self._send_json(websocket, {"id": request_id, "result": dict(result)})

    async def _send_error(
        self,
        websocket: ServerConnection,
        request_id: str,
        code: str,
        message: str,
    ) -> None:
        await self._send_json(
            websocket,
            {"id": request_id, "error": {"code": code, "message": message}},
        )

    async def _send_json(self, websocket: ServerConnection, payload: JsonObject) -> None:
        await websocket.send(json.dumps(payload, ensure_ascii=False))


def origin_is_allowed(origin: str | None, *, port: int) -> bool:
    if origin is None:
        return False
    parsed = urlparse(origin)
    if parsed.scheme != "http" or parsed.username or parsed.password:
        return False
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        return False
    host = parsed.hostname
    if host not in {"127.0.0.1", "localhost"}:
        return False
    try:
        origin_port = parsed.port
    except ValueError:
        return False
    return origin_port == port


def origins_for_port(port: int) -> tuple[Origin, ...]:
    return (Origin(f"http://127.0.0.1:{port}"), Origin(f"http://localhost:{port}"))


def _harness_error_code(exc: HarnessError) -> str:
    if exc.code == "SESSION_ALREADY_OWNED":
        return "CONFLICT"
    return "UNAVAILABLE"


def _http_token(request: Request) -> str | None:
    header = request.headers.get("Authorization")
    if isinstance(header, str) and header.startswith("Bearer "):
        token = header[len("Bearer ") :]
        return token if token else None
    return None


def _query_first(query: dict[str, list[str]], name: str) -> str | None:
    values = query.get(name)
    if not values:
        return None
    return values[0]


def _query_flag(query: dict[str, list[str]], name: str) -> bool | None:
    raw = _query_first(query, name)
    if raw is None:
        return None
    lowered = raw.strip().lower()
    if lowered in {"1", "true", "yes"}:
        return True
    if lowered in {"0", "false", "no"}:
        return False
    raise TodoStoreError(f"{name} must be a boolean")


def _token_matches(candidate: object, expected: str) -> bool:
    if not isinstance(candidate, str):
        return False
    try:
        return secrets.compare_digest(candidate, expected)
    except (TypeError, ValueError):
        return False


def _resolve_static_dir(static_dir: Path | None) -> Path | None:
    if static_dir is not None:
        return static_dir
    env_dir = os.environ.get("MYBOT_WEB_UI_DIR")
    if env_dir:
        return Path(env_dir)
    if _DEFAULT_STATIC_DIR.is_dir():
        return _DEFAULT_STATIC_DIR
    return None


def _static_response(static_dir: Path | None, path: str) -> Response:
    if static_dir is None or not static_dir.is_dir():
        return _http_response(404, "Not Found", b"not found", "text/plain; charset=utf-8")
    relative = "index.html" if path in {"", "/"} else unquote(path.lstrip("/"))
    candidate = (static_dir / relative).resolve()
    try:
        candidate.relative_to(static_dir.resolve())
    except ValueError:
        return _http_response(404, "Not Found", b"not found", "text/plain; charset=utf-8")
    if candidate.is_dir():
        candidate = candidate / "index.html"
    if not candidate.is_file():
        index = static_dir / "index.html"
        if "." not in Path(relative).name and index.is_file():
            candidate = index
        else:
            return _http_response(404, "Not Found", b"not found", "text/plain; charset=utf-8")
    body = candidate.read_bytes()
    mime = _STATIC_MIME.get(candidate.suffix.lower())
    if mime is None:
        guessed, _encoding = mimetypes.guess_type(candidate.name)
        mime = guessed or "application/octet-stream"
    return _http_response(200, "OK", body, mime)


def _http_response(status: int, reason: str, body: bytes, content_type: str) -> Response:
    headers = Headers(
        [
            ("Content-Type", content_type),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
        ]
    )
    return Response(status, reason, headers, body)


def _message_payload(record: MessageRecord) -> JsonObject:
    if record.role == "user":
        return {
            "id": record.id,
            "role": "user",
            "status": "delivered",
            "text": record.text or "",
        }
    if record.status == "completed":
        return {
            "id": record.id,
            "role": "assistant",
            "status": "completed",
            "text": record.text or "",
        }
    if record.status == "failed":
        return {
            "id": record.id,
            "role": "assistant",
            "status": "failed",
            "error": {
                "code": record.error_code or "UNAVAILABLE",
                "message": client_error_message(record.error_message),
            },
        }
    return {"id": record.id, "role": "assistant", "status": record.status}


def _operation_payload(record: OperationRecord) -> JsonObject:
    payload: JsonObject = {
        "session_id": record.session_id,
        "operation_id": record.id,
        "status": record.status,
    }
    if record.run_id is not None:
        payload["run_id"] = record.run_id
    return payload
