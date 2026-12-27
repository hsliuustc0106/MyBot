"""In-memory CHAT-C1 server used by quarantined contract cases in S1.



S2 replaces this with the real Gateway. The contract tests talk to
CHAT_C1_WS_URL when that variable is set.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass, field
from typing import cast

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.protocol import State

from testing.chat_c1.fake_server import send_json

JsonObject = dict[str, object]
MAX_TEXT_BYTES = 32768
STREAM_EVENTS = frozenset(
    {
        "run.started",
        "message.delta",
        "reply.terminal",
        "state.changed",
        "queue.updated",
        "tool.progress",
        "note.written",
        "approval.requested",
    }
)

KNOWN_FEATURES = (
    "host.approval",
    "session.multi",
    "turn.queue",
    "tool.progress",
    "note.undo",
)
FEATURE_METHODS = {
    "session.list": "session.multi",
    "session.create": "session.multi",
    "session.rename": "session.multi",
    "session.delete": "session.multi",
    "queue.list": "turn.queue",
    "queue.edit": "turn.queue",
    "queue.cancel": "turn.queue",
    "note.undo": "note.undo",
}


@dataclass
class _QueueItem:
    queue_id: str
    operation_id: str
    text: str


@dataclass
class _NoteWrite:
    write_id: str
    session_id: str
    path: str
    summary: str
    sha256: str
    content: str
    undone: bool = False


@dataclass
class _Session:
    session_id: str
    title: str
    messages: list[JsonObject] = field(default_factory=lambda: [])
    operations: dict[str, JsonObject] = field(default_factory=lambda: {})
    active_run: JsonObject | None = None
    state: str = "idle"
    queue: list[_QueueItem] = field(default_factory=lambda: [])
    stream_task: asyncio.Task[None] | None = None
    pending_approval: bool = False


@dataclass
class _Connection:
    websocket: ServerConnection
    session_id: str
    features: frozenset[str]


class ReferenceChatServer:
    """Minimal CHAT-C1 behaviour for the eight contract cases."""

    def __init__(self, *, token: str = "local-dev-token") -> None:
        self._token = token
        self._server: Server | None = None
        self.url = ""
        self.session_id = "sess-1"
        self._sessions: dict[str, _Session] = {
            "sess-1": _Session(session_id="sess-1", title="default")
        }
        self._killed = False
        self._clients: list[ServerConnection] = []
        self._connections: dict[ServerConnection, _Connection] = {}
        self._idempotent: dict[str, JsonObject] = {}
        self._notes: dict[str, _NoteWrite] = {}
        self._next_session = 2
        self._next_queue = 1
        self.chunk_delay = 0.05
        self._stream_gate = asyncio.Event()
        self._stream_gate.set()

    @property
    def messages(self) -> list[JsonObject]:
        return self._sessions[self.session_id].messages

    @property
    def operations(self) -> dict[str, JsonObject]:
        return self._sessions[self.session_id].operations

    @property
    def active_run(self) -> JsonObject | None:
        return self._sessions[self.session_id].active_run

    @active_run.setter
    def active_run(self, value: JsonObject | None) -> None:
        self._sessions[self.session_id].active_run = value

    @property
    def state(self) -> str:
        return self._sessions[self.session_id].state

    @state.setter
    def state(self, value: str) -> None:
        self._sessions[self.session_id].state = value

    @property
    def _stream_task(self) -> asyncio.Task[None] | None:
        return self._sessions[self.session_id].stream_task

    @_stream_task.setter
    def _stream_task(self, value: asyncio.Task[None] | None) -> None:
        self._sessions[self.session_id].stream_task = value

    def pause_streams(self) -> None:
        self._stream_gate.clear()

    def resume_streams(self) -> None:
        self._stream_gate.set()

    async def start(self) -> str:
        self._server = await serve(self._on_client, "127.0.0.1", 0)
        sockets = self._server.sockets
        if not sockets:
            raise RuntimeError("reference server 没有监听套接字")
        port = sockets[0].getsockname()[1]
        self.url = f"ws://127.0.0.1:{port}"
        return self.url

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def kill(self) -> None:
        self._killed = True
        session = self._sessions[self.session_id]
        if session.stream_task is not None:
            session.stream_task.cancel()
            session.stream_task = None
        if session.active_run is not None:
            operation_id = str(session.active_run["operation_id"])
            run_id = session.active_run["run_id"]
            session.operations[operation_id]["status"] = "unknown"
            session.operations[operation_id]["run_id"] = run_id
            assistant: JsonObject = {
                "id": "msg-unknown",
                "role": "assistant",
                "status": "unknown",
            }
            session.messages.append(assistant)
            session.active_run = None
            session.state = "idle"
        clients = list(self._clients)
        self._clients.clear()
        for client in clients:
            await client.close()

    async def publish_tool_progress(
        self,
        *,
        session_id: str,
        run_id: str,
        invocation_id: str,
        tool: str,
        status: str,
        elapsed_ms: int,
        arguments: JsonObject,
        result_summary: str,
    ) -> None:
        await self._broadcast(
            "tool.progress",
            {
                "session_id": session_id,
                "run_id": run_id,
                "invocation_id": invocation_id,
                "tool": tool,
                "status": status,
                "elapsed_ms": elapsed_ms,
                "arguments": self._cap_tool_arguments(arguments),
                "result_summary": result_summary[:512],
            },
            required_feature="tool.progress",
        )

    async def publish_note_written(
        self,
        *,
        session_id: str,
        write_id: str,
        path: str,
        summary: str,
        content: str,
    ) -> str:
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        self._notes[write_id] = _NoteWrite(
            write_id=write_id,
            session_id=session_id,
            path=path,
            summary=summary,
            sha256=digest,
            content=content,
        )
        await self._broadcast(
            "note.written",
            {
                "session_id": session_id,
                "write_id": write_id,
                "path": path,
                "summary": summary,
                "sha256": digest,
            },
            required_feature="note.undo",
        )
        return digest

    def mutate_note(self, write_id: str, content: str) -> None:
        self._notes[write_id].content = content

    async def _on_client(self, websocket: ServerConnection) -> None:
        self._clients.append(websocket)
        opened = False
        try:
            await self._serve_client(websocket, opened)
        finally:
            self._drop_connection(websocket)

    async def _serve_client(self, websocket: ServerConnection, opened: bool) -> None:
        async for raw in websocket:
            if not isinstance(raw, str):
                continue
            loaded = json.loads(raw)
            if not isinstance(loaded, dict):
                continue
            request = cast(JsonObject, loaded)
            request_id = request.get("id")
            method = request.get("method")
            params = request.get("params")
            if not isinstance(request_id, str) or not isinstance(method, str):
                continue
            if not isinstance(params, dict):
                await send_json(
                    websocket,
                    {
                        "id": request_id,
                        "error": {"code": "INVALID", "message": "params must be object"},
                    },
                )
                continue
            typed_params = cast(JsonObject, params)
            if method == "session.open":
                token = typed_params.get("token")
                if token != self._token:
                    await send_json(
                        websocket,
                        {
                            "id": request_id,
                            "error": {"code": "UNAUTHORIZED", "message": "bad token"},
                        },
                    )
                    continue
                opened = True
                negotiated = self._negotiate(typed_params.get("features"))
                requested_session = typed_params.get("session_id")
                session_id = self.session_id
                if isinstance(requested_session, str) and requested_session in self._sessions:
                    session_id = requested_session
                self._connections[websocket] = _Connection(
                    websocket=websocket,
                    session_id=session_id,
                    features=frozenset(negotiated),
                )
                await send_json(
                    websocket,
                    {
                        "id": request_id,
                        "result": {
                            "protocol": "CHAT-C1/v0",
                            "session_id": session_id,
                            "features": negotiated,
                        },
                    },
                )
                continue
            if not opened:
                await send_json(
                    websocket,
                    {
                        "id": request_id,
                        "error": {"code": "UNAUTHORIZED", "message": "session.open required"},
                    },
                )
                continue
            await self._dispatch(websocket, request_id, method, typed_params)

    def _negotiate(self, raw: object) -> list[str]:
        if not isinstance(raw, list):
            return []
        typed_raw = cast(list[object], raw)
        requested = [item for item in typed_raw if isinstance(item, str)]
        negotiated: list[str] = []
        for feature in KNOWN_FEATURES:
            if feature in requested and feature not in negotiated:
                negotiated.append(feature)
        return negotiated

    async def _dispatch(
        self,
        websocket: ServerConnection,
        request_id: str,
        method: str,
        params: JsonObject,
    ) -> None:
        connection = self._connections[websocket]
        required = FEATURE_METHODS.get(method)
        if required is not None and required not in connection.features:
            await self._error(websocket, request_id, "INVALID", "unknown method")
            return
        if method == "session.list":
            await self._session_list(websocket, request_id)
            return
        if method == "session.create":
            await self._session_create(websocket, request_id, params)
            return
        if method == "session.rename":
            await self._session_rename(websocket, request_id, params)
            return
        if method == "session.delete":
            await self._session_delete(websocket, request_id, params)
            return
        session = self._resolve_session(connection, params)
        if session is None:
            await self._error(websocket, request_id, "NOT_FOUND", "unknown session")
            return
        succeeded = False
        if method == "message.list":
            await send_json(
                websocket,
                {
                    "id": request_id,
                    "result": {
                        "session_id": session.session_id,
                        "messages": list(session.messages),
                    },
                },
            )
            succeeded = True
        elif method == "message.send":
            succeeded = await self._send(websocket, request_id, params, session, connection)
        elif method == "reply.stop":
            succeeded = await self._stop(websocket, request_id, session)
        elif method == "operation.get":
            operation_id = params.get("operation_id")
            if not isinstance(operation_id, str) or operation_id not in session.operations:
                await self._error(websocket, request_id, "NOT_FOUND", "unknown operation")
                return
            await send_json(
                websocket,
                {
                    "id": request_id,
                    "result": self._public_operation(session.operations[operation_id]),
                },
            )
            succeeded = True
        elif method == "state.sync":
            await send_json(
                websocket,
                {
                    "id": request_id,
                    "result": {
                        "session_id": session.session_id,
                        "state": session.state,
                        "active_run": session.active_run,
                        "last_message_id": session.messages[-1]["id"] if session.messages else None,
                    },
                },
            )
            succeeded = True
        elif method == "history.clear":
            if session.state == "running":
                await self._error(websocket, request_id, "BUSY", "session is busy")
                return
            session.messages.clear()
            await send_json(
                websocket,
                {"id": request_id, "result": {"session_id": session.session_id}},
            )
            succeeded = True
        elif method == "queue.list":
            await send_json(
                websocket,
                {
                    "id": request_id,
                    "result": {
                        "session_id": session.session_id,
                        "items": self._queue_payload(session),
                    },
                },
            )
            succeeded = True
        elif method == "queue.edit":
            succeeded = await self._queue_edit(websocket, request_id, params, session)
        elif method == "queue.cancel":
            succeeded = await self._queue_cancel(websocket, request_id, params, session)
        elif method == "note.undo":
            succeeded = await self._note_undo(websocket, request_id, params, session)
        else:
            await self._error(websocket, request_id, "INVALID", "unknown method")
            return
        if succeeded:
            self._focus(connection, session.session_id)

    def _resolve_session(self, connection: _Connection, params: JsonObject) -> _Session | None:
        requested = params.get("session_id")
        if "session.multi" in connection.features:
            if not isinstance(requested, str):
                return None
            return self._sessions.get(requested)
        if requested != connection.session_id:
            return None
        return self._sessions.get(connection.session_id)

    async def _session_list(self, websocket: ServerConnection, request_id: str) -> None:
        sessions = [
            {
                "session_id": item.session_id,
                "title": item.title,
                "status": self._list_status(item),
            }
            for item in self._sessions.values()
        ]
        await send_json(websocket, {"id": request_id, "result": {"sessions": sessions}})

    def _list_status(self, session: _Session) -> str:
        if session.pending_approval:
            return "pending_approval"
        if session.state == "running":
            return "running"
        return "idle"

    async def _session_create(
        self,
        websocket: ServerConnection,
        request_id: str,
        params: JsonObject,
    ) -> None:
        operation_id = params.get("operation_id")
        if not isinstance(operation_id, str) or operation_id == "":
            await self._error(websocket, request_id, "INVALID", "bad create params")
            return
        replay = self._replay(operation_id, params)
        if replay is not None:
            await self._finish_replay(websocket, request_id, replay)
            return
        title = params.get("title")
        if title is None:
            title_text = f"session-{self._next_session}"
        elif isinstance(title, str) and title:
            title_text = title
        else:
            await self._error(websocket, request_id, "INVALID", "bad title")
            return
        session_id = f"sess-{self._next_session}"
        self._next_session += 1
        session = _Session(session_id=session_id, title=title_text)
        self._sessions[session_id] = session
        result: JsonObject = {
            "session_id": session_id,
            "title": title_text,
            "status": "idle",
        }
        self._store_replay(operation_id, params, result)
        await send_json(websocket, {"id": request_id, "result": result})
        await self._emit_status(session, "idle")

    async def _session_rename(
        self,
        websocket: ServerConnection,
        request_id: str,
        params: JsonObject,
    ) -> None:
        operation_id = params.get("operation_id")
        session_id = params.get("session_id")
        title = params.get("title")
        if (
            not isinstance(operation_id, str)
            or not isinstance(session_id, str)
            or not isinstance(title, str)
            or title == ""
        ):
            await self._error(websocket, request_id, "INVALID", "bad rename params")
            return
        replay = self._replay(operation_id, params)
        if replay is not None:
            await self._finish_replay(websocket, request_id, replay)
            if "error" not in replay:
                self._focus(self._connections[websocket], session_id)
            return
        session = self._sessions.get(session_id)
        if session is None:
            await self._error(websocket, request_id, "NOT_FOUND", "unknown session")
            return
        session.title = title
        result: JsonObject = {
            "session_id": session_id,
            "title": title,
            "status": self._list_status(session),
        }
        self._store_replay(operation_id, params, result)
        await send_json(websocket, {"id": request_id, "result": result})
        self._focus(self._connections[websocket], session_id)
        await self._emit_status(session, "renamed")

    async def _session_delete(
        self,
        websocket: ServerConnection,
        request_id: str,
        params: JsonObject,
    ) -> None:
        operation_id = params.get("operation_id")
        session_id = params.get("session_id")
        if not isinstance(operation_id, str) or not isinstance(session_id, str):
            await self._error(websocket, request_id, "INVALID", "bad delete params")
            return
        replay = self._replay(operation_id, params)
        if replay is not None:
            await self._finish_replay(websocket, request_id, replay)
            if "error" not in replay:
                self._focus(self._connections[websocket], session_id)
            return
        session = self._sessions.get(session_id)
        if session is None:
            await self._error(websocket, request_id, "NOT_FOUND", "unknown session")
            return
        if session.state == "running":
            await self._error(websocket, request_id, "BUSY", "session is busy")
            return
        del self._sessions[session_id]
        result: JsonObject = {"session_id": session_id}
        self._store_replay(operation_id, params, result)
        await send_json(websocket, {"id": request_id, "result": result})
        self._focus(self._connections[websocket], session_id)
        await self._broadcast(
            "session.status",
            {"session_id": session_id, "status": "deleted"},
            required_feature="session.multi",
        )

    async def _send(
        self,
        websocket: ServerConnection,
        request_id: str,
        params: JsonObject,
        session: _Session,
        connection: _Connection,
    ) -> bool:
        operation_id = params.get("operation_id")
        text = params.get("text")
        mode = params.get("mode")
        if not isinstance(operation_id, str) or not isinstance(text, str):
            await self._error(websocket, request_id, "INVALID", "bad send params")
            return False
        if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
            await self._error(websocket, request_id, "INVALID", "text exceeds 32768 bytes")
            return False
        if mode is not None:
            if "turn.queue" not in connection.features:
                await self._error(websocket, request_id, "INVALID", "unknown method")
                return False
            if mode not in {"queue", "interrupt"}:
                await self._error(websocket, request_id, "INVALID", "bad mode")
                return False
        existing = session.operations.get(operation_id)
        if existing is not None:
            previous = existing.get("text")
            previous_mode = existing.get("mode")
            if previous != text or previous_mode != mode:
                await self._error(websocket, request_id, "CONFLICT", "operation payload mismatch")
                return False
            result = existing.get("send_result")
            if isinstance(result, dict):
                await send_json(websocket, {"id": request_id, "result": result})
                return True
        if session.state == "running":
            if mode == "queue":
                await self._enqueue(websocket, request_id, session, operation_id, text, mode)
                return True
            if mode == "interrupt":
                await self._cancel_running(session, emit=True)
            else:
                await self._error(websocket, request_id, "BUSY", "session is busy")
                return False
        result = self._prepare_run(session, operation_id, text, mode)
        await send_json(websocket, {"id": request_id, "result": result})
        await self._launch_run(session, operation_id, text)
        return True

    async def _enqueue(
        self,
        websocket: ServerConnection,
        request_id: str,
        session: _Session,
        operation_id: str,
        text: str,
        mode: object,
    ) -> None:
        queue_id = f"q-{self._next_queue}"
        self._next_queue += 1
        session.queue.append(_QueueItem(queue_id=queue_id, operation_id=operation_id, text=text))
        result: JsonObject = {
            "session_id": session.session_id,
            "operation_id": operation_id,
            "queue_id": queue_id,
            "status": "queued",
            "position": len(session.queue),
        }
        session.operations[operation_id] = {
            "session_id": session.session_id,
            "operation_id": operation_id,
            "status": "accepted",
            "text": text,
            "mode": mode,
            "send_result": result,
        }
        await send_json(websocket, {"id": request_id, "result": result})
        await self._emit_queue(session)

    def _prepare_run(
        self,
        session: _Session,
        operation_id: str,
        text: str,
        mode: object,
    ) -> JsonObject:
        user_id = f"msg-u-{operation_id}"
        run_id = f"run-{operation_id}"
        session.messages.append(
            {"id": user_id, "role": "user", "status": "delivered", "text": text}
        )
        result: JsonObject = {
            "session_id": session.session_id,
            "operation_id": operation_id,
            "user_message_id": user_id,
            "run_id": run_id,
        }
        previous = session.operations.get(operation_id, {})
        kept = previous.get("send_result")
        session.operations[operation_id] = {
            "session_id": session.session_id,
            "operation_id": operation_id,
            "status": "running",
            "run_id": run_id,
            "text": text,
            "mode": mode if mode is not None else previous.get("mode"),
            "user_message_id": user_id,
            "send_result": kept if isinstance(kept, dict) else result,
        }
        session.active_run = {
            "run_id": run_id,
            "operation_id": operation_id,
            "last_seq": 0,
            "draft_text": "",
        }
        session.state = "running"
        return result

    async def _launch_run(self, session: _Session, operation_id: str, text: str) -> None:
        run_id = f"run-{operation_id}"
        await self._broadcast(
            "run.started",
            {
                "session_id": session.session_id,
                "run_id": run_id,
                "operation_id": operation_id,
            },
        )
        await self._emit_status(session, "running")
        session.stream_task = asyncio.create_task(
            self._stream_reply(session, operation_id, run_id, text)
        )

    async def _stream_reply(
        self,
        session: _Session,
        operation_id: str,
        run_id: str,
        text: str,
    ) -> None:
        reply = f"echo:{text}"
        seq = 0
        draft = ""
        try:
            for chunk in reply:
                await self._stream_gate.wait()
                await asyncio.sleep(self.chunk_delay)
                if session.state != "running" or session.active_run is None:
                    return
                seq += 1
                draft += chunk
                session.active_run["last_seq"] = seq
                session.active_run["draft_text"] = draft
                await self._broadcast(
                    "message.delta",
                    {
                        "session_id": session.session_id,
                        "run_id": run_id,
                        "seq": seq,
                        "delta": chunk,
                    },
                )
            assistant: JsonObject = {
                "id": f"msg-a-{operation_id}",
                "role": "assistant",
                "status": "completed",
                "text": reply,
            }
            session.messages.append(assistant)
            session.operations[operation_id]["status"] = "completed"
            session.active_run = None
            session.state = "idle"
            await self._broadcast(
                "reply.terminal",
                {
                    "session_id": session.session_id,
                    "run_id": run_id,
                    "status": "completed",
                    "message": assistant,
                },
            )
            await self._broadcast(
                "state.changed",
                {"session_id": session.session_id, "state": "idle"},
            )
            await self._emit_status(session, "idle")
            await self._drain_queue(session)
        except asyncio.CancelledError:
            return

    async def _drain_queue(self, session: _Session) -> None:
        if session.state == "running" or not session.queue:
            return
        item = session.queue.pop(0)
        await self._emit_queue(session)
        self._prepare_run(session, item.operation_id, item.text, "queue")
        await self._launch_run(session, item.operation_id, item.text)

    async def _stop(
        self,
        websocket: ServerConnection,
        request_id: str,
        session: _Session,
    ) -> bool:
        if session.active_run is None:
            await send_json(
                websocket,
                {
                    "id": request_id,
                    "result": {
                        "session_id": session.session_id,
                        "run_id": None,
                        "status": "idle",
                    },
                },
            )
            return True
        run_id = str(session.active_run["run_id"])
        await self._cancel_running(session, emit=True)
        await send_json(
            websocket,
            {
                "id": request_id,
                "result": {
                    "session_id": session.session_id,
                    "run_id": run_id,
                    "status": "cancelled",
                },
            },
        )
        return True

    async def _cancel_running(self, session: _Session, *, emit: bool) -> None:
        if session.active_run is None:
            return
        run_id = str(session.active_run["run_id"])
        operation_id = str(session.active_run["operation_id"])
        if session.stream_task is not None:
            session.stream_task.cancel()
            session.stream_task = None
        assistant: JsonObject = {
            "id": f"msg-a-{operation_id}",
            "role": "assistant",
            "status": "cancelled",
        }
        session.messages.append(assistant)
        session.operations[operation_id]["status"] = "cancelled"
        session.active_run = None
        session.state = "idle"
        if emit:
            await self._broadcast(
                "reply.terminal",
                {
                    "session_id": session.session_id,
                    "run_id": run_id,
                    "status": "cancelled",
                    "message": assistant,
                },
            )
            await self._emit_status(session, "idle")

    async def _queue_edit(
        self,
        websocket: ServerConnection,
        request_id: str,
        params: JsonObject,
        session: _Session,
    ) -> bool:
        queue_id = params.get("queue_id")
        operation_id = params.get("operation_id")
        text = params.get("text")
        if (
            not isinstance(queue_id, str)
            or not isinstance(operation_id, str)
            or not isinstance(text, str)
        ):
            await self._error(websocket, request_id, "INVALID", "bad queue edit params")
            return False
        if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
            await self._error(websocket, request_id, "INVALID", "text exceeds 32768 bytes")
            return False
        replay = self._replay(operation_id, params)
        if replay is not None:
            await self._finish_replay(websocket, request_id, replay)
            return "error" not in replay
        for index, item in enumerate(session.queue):
            if item.queue_id == queue_id:
                item.text = text
                payload = self._queue_payload(session)[index]
                result: JsonObject = {"session_id": session.session_id, "item": payload}
                self._store_replay(operation_id, params, result)
                await send_json(websocket, {"id": request_id, "result": result})
                await self._emit_queue(session)
                return True
        await self._error(websocket, request_id, "NOT_FOUND", "unknown queue item")
        return False

    async def _queue_cancel(
        self,
        websocket: ServerConnection,
        request_id: str,
        params: JsonObject,
        session: _Session,
    ) -> bool:
        queue_id = params.get("queue_id")
        operation_id = params.get("operation_id")
        if not isinstance(queue_id, str) or not isinstance(operation_id, str):
            await self._error(websocket, request_id, "INVALID", "bad queue cancel params")
            return False
        replay = self._replay(operation_id, params)
        if replay is not None:
            await self._finish_replay(websocket, request_id, replay)
            return "error" not in replay
        for item in list(session.queue):
            if item.queue_id == queue_id:
                session.queue.remove(item)
                result: JsonObject = {
                    "session_id": session.session_id,
                    "queue_id": queue_id,
                }
                self._store_replay(operation_id, params, result)
                await send_json(websocket, {"id": request_id, "result": result})
                await self._emit_queue(session)
                return True
        await self._error(websocket, request_id, "NOT_FOUND", "unknown queue item")
        return False

    async def _note_undo(
        self,
        websocket: ServerConnection,
        request_id: str,
        params: JsonObject,
        session: _Session,
    ) -> bool:
        write_id = params.get("write_id")
        operation_id = params.get("operation_id")
        if not isinstance(write_id, str) or not isinstance(operation_id, str):
            await self._error(websocket, request_id, "INVALID", "bad undo params")
            return False
        replay = self._replay(operation_id, params)
        if replay is not None:
            await self._finish_replay(websocket, request_id, replay)
            return "error" not in replay
        note = self._notes.get(write_id)
        if note is None or note.session_id != session.session_id:
            await self._error(websocket, request_id, "NOT_FOUND", "unknown write")
            return False
        current = hashlib.sha256(note.content.encode("utf-8")).hexdigest()
        if note.undone:
            result: JsonObject = {
                "session_id": session.session_id,
                "write_id": write_id,
                "status": "undone",
            }
            self._store_replay(operation_id, params, result)
            await send_json(websocket, {"id": request_id, "result": result})
            return True
        if current != note.sha256:
            await self._error(websocket, request_id, "CONFLICT", "note was modified")
            return False
        note.undone = True
        note.content = ""
        result = {
            "session_id": session.session_id,
            "write_id": write_id,
            "status": "undone",
        }
        self._store_replay(operation_id, params, result)
        await send_json(websocket, {"id": request_id, "result": result})
        return True

    def _focus(self, connection: _Connection, session_id: str) -> None:
        if "session.multi" in connection.features:
            connection.session_id = session_id

    def _cap_tool_arguments(self, arguments: JsonObject) -> JsonObject:
        capped: JsonObject = {}
        for key, value in arguments.items():
            if len(capped) >= 16:
                break
            if key == "" or len(key) > 64:
                continue
            if isinstance(value, str):
                capped[key] = value[:256]
                continue
            if isinstance(value, bool) or value is None or isinstance(value, int | float):
                capped[key] = value
        return capped

    def _queue_payload(self, session: _Session) -> list[JsonObject]:
        items: list[JsonObject] = []
        for index, item in enumerate(session.queue, start=1):
            items.append(
                {
                    "queue_id": item.queue_id,
                    "operation_id": item.operation_id,
                    "text": item.text,
                    "position": index,
                }
            )
        return items

    async def _emit_queue(self, session: _Session) -> None:
        await self._broadcast(
            "queue.updated",
            {"session_id": session.session_id, "items": self._queue_payload(session)},
            required_feature="turn.queue",
        )

    async def _emit_status(self, session: _Session, status: str) -> None:
        params: JsonObject = {"session_id": session.session_id, "status": status}
        if status == "renamed":
            params["title"] = session.title
        await self._broadcast("session.status", params, required_feature="session.multi")

    async def _broadcast(
        self,
        event: str,
        params: JsonObject,
        *,
        required_feature: str | None = None,
    ) -> None:
        frame: JsonObject = {"event": event, "params": params}
        session_id = params.get("session_id")
        for connection in list(self._connections.values()):
            if required_feature is not None and required_feature not in connection.features:
                continue
            if connection.websocket.state != State.OPEN:
                self._drop_connection(connection.websocket)
                continue
            if event == "session.status":
                if "session.multi" not in connection.features:
                    continue
                await self._send_event(connection.websocket, frame)
                continue
            if (
                event in STREAM_EVENTS
                and isinstance(session_id, str)
                and connection.session_id != session_id
            ):
                continue
            await self._send_event(connection.websocket, frame)

    def _public_operation(self, stored: JsonObject) -> JsonObject:
        result: JsonObject = {
            "session_id": stored["session_id"],
            "operation_id": stored["operation_id"],
            "status": stored["status"],
        }
        run_id = stored.get("run_id")
        if isinstance(run_id, str) and run_id:
            result["run_id"] = run_id
        error = stored.get("error")
        if isinstance(error, dict):
            result["error"] = error
        return result

    def _drop_connection(self, websocket: ServerConnection) -> None:
        if websocket in self._clients:
            self._clients.remove(websocket)
        self._connections.pop(websocket, None)

    async def _send_event(self, websocket: ServerConnection, frame: JsonObject) -> None:
        try:
            await send_json(websocket, frame)
        except ConnectionClosed:
            self._drop_connection(websocket)

    def _replay(self, operation_id: str, params: JsonObject) -> JsonObject | None:
        stored = self._idempotent.get(operation_id)
        if stored is None:
            return None
        previous = stored.get("params")
        if previous != params:
            return {"error": {"code": "CONFLICT", "message": "operation payload mismatch"}}
        result = stored.get("result")
        if isinstance(result, dict):
            return {"result": result}
        return None

    def _store_replay(self, operation_id: str, params: JsonObject, result: JsonObject) -> None:
        self._idempotent[operation_id] = {"params": dict(params), "result": result}

    async def _finish_replay(
        self,
        websocket: ServerConnection,
        request_id: str,
        replay: JsonObject,
    ) -> None:
        error = replay.get("error")
        if isinstance(error, dict):
            await send_json(websocket, {"id": request_id, "error": error})
            return
        result = replay.get("result")
        await send_json(websocket, {"id": request_id, "result": result})

    async def _error(
        self,
        websocket: ServerConnection,
        request_id: str,
        code: str,
        message: str,
    ) -> None:
        await send_json(
            websocket,
            {"id": request_id, "error": {"code": code, "message": message}},
        )
