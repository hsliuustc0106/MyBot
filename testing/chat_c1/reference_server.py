"""In-memory CHAT-C1 server used by quarantined contract cases in S1.



S2 replaces this with the real Gateway. The contract tests talk to
CHAT_C1_WS_URL when that variable is set.
"""

from __future__ import annotations

import asyncio
import json
from typing import cast

from websockets.asyncio.server import Server, ServerConnection, serve

from testing.chat_c1.fake_server import send_json

JsonObject = dict[str, object]


class ReferenceChatServer:
    """Minimal CHAT-C1 behaviour for the eight contract cases."""

    def __init__(self, *, token: str = "local-dev-token") -> None:
        self._token = token
        self._server: Server | None = None
        self.url = ""
        self.session_id = "sess-1"
        self.messages: list[JsonObject] = []
        self.operations: dict[str, JsonObject] = {}
        self.active_run: JsonObject | None = None
        self.state = "idle"
        self._killed = False
        self._clients: list[ServerConnection] = []
        self._stream_task: asyncio.Task[None] | None = None
        self.chunk_delay = 0.05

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
        if self._stream_task is not None:
            self._stream_task.cancel()
            self._stream_task = None
        if self.active_run is not None:
            operation_id = str(self.active_run["operation_id"])
            run_id = self.active_run["run_id"]
            self.operations[operation_id]["status"] = "unknown"
            self.operations[operation_id]["run_id"] = run_id
            assistant: JsonObject = {
                "id": "msg-unknown",
                "role": "assistant",
                "status": "unknown",
            }
            self.messages.append(assistant)
            self.active_run = None
            self.state = "idle"
        clients = list(self._clients)
        self._clients.clear()
        for client in clients:
            await client.close()

    async def _on_client(self, websocket: ServerConnection) -> None:
        self._clients.append(websocket)
        opened = False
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
                await send_json(
                    websocket,
                    {
                        "id": request_id,
                        "result": {
                            "protocol": "CHAT-C1/v0",
                            "session_id": self.session_id,
                            "features": [],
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

    async def _dispatch(
        self,
        websocket: ServerConnection,
        request_id: str,
        method: str,
        params: JsonObject,
    ) -> None:
        if method == "message.list":
            await send_json(
                websocket,
                {
                    "id": request_id,
                    "result": {"session_id": self.session_id, "messages": list(self.messages)},
                },
            )
            return
        if method == "message.send":
            await self._send(websocket, request_id, params)
            return
        if method == "reply.stop":
            await self._stop(websocket, request_id)
            return
        if method == "operation.get":
            operation_id = params.get("operation_id")
            if not isinstance(operation_id, str) or operation_id not in self.operations:
                await send_json(
                    websocket,
                    {
                        "id": request_id,
                        "error": {"code": "NOT_FOUND", "message": "unknown operation"},
                    },
                )
                return
            await send_json(websocket, {"id": request_id, "result": self.operations[operation_id]})
            return
        if method == "state.sync":
            await send_json(
                websocket,
                {
                    "id": request_id,
                    "result": {
                        "session_id": self.session_id,
                        "state": self.state,
                        "active_run": self.active_run,
                        "last_message_id": self.messages[-1]["id"] if self.messages else None,
                    },
                },
            )
            return
        if method == "history.clear":
            if self.state == "running":
                await send_json(
                    websocket,
                    {"id": request_id, "error": {"code": "BUSY", "message": "session is busy"}},
                )
                return
            self.messages.clear()
            await send_json(
                websocket,
                {"id": request_id, "result": {"session_id": self.session_id}},
            )
            return
        await send_json(
            websocket,
            {"id": request_id, "error": {"code": "INVALID", "message": "unknown method"}},
        )

    async def _send(
        self,
        websocket: ServerConnection,
        request_id: str,
        params: JsonObject,
    ) -> None:
        operation_id = params.get("operation_id")
        text = params.get("text")
        if not isinstance(operation_id, str) or not isinstance(text, str):
            await send_json(
                websocket,
                {"id": request_id, "error": {"code": "INVALID", "message": "bad send params"}},
            )
            return
        existing = self.operations.get(operation_id)
        if existing is not None:
            previous = existing.get("text")
            if previous != text:
                await send_json(
                    websocket,
                    {
                        "id": request_id,
                        "error": {"code": "CONFLICT", "message": "operation payload mismatch"},
                    },
                )
                return
            await send_json(
                websocket,
                {
                    "id": request_id,
                    "result": {
                        "session_id": self.session_id,
                        "operation_id": operation_id,
                        "user_message_id": existing["user_message_id"],
                        "run_id": existing["run_id"],
                    },
                },
            )
            return
        if self.state == "running":
            await send_json(
                websocket,
                {"id": request_id, "error": {"code": "BUSY", "message": "session is busy"}},
            )
            return
        user_id = f"msg-u-{operation_id}"
        run_id = f"run-{operation_id}"
        self.messages.append({"id": user_id, "role": "user", "status": "delivered", "text": text})
        self.operations[operation_id] = {
            "session_id": self.session_id,
            "operation_id": operation_id,
            "status": "running",
            "run_id": run_id,
            "text": text,
            "user_message_id": user_id,
        }
        self.active_run = {
            "run_id": run_id,
            "operation_id": operation_id,
            "last_seq": 0,
            "draft_text": "",
        }
        self.state = "running"
        await send_json(
            websocket,
            {
                "id": request_id,
                "result": {
                    "session_id": self.session_id,
                    "operation_id": operation_id,
                    "user_message_id": user_id,
                    "run_id": run_id,
                },
            },
        )
        await send_json(
            websocket,
            {
                "event": "run.started",
                "params": {
                    "session_id": self.session_id,
                    "run_id": run_id,
                    "operation_id": operation_id,
                },
            },
        )
        self._stream_task = asyncio.create_task(
            self._stream_reply(websocket, operation_id, run_id, text)
        )

    async def _stream_reply(
        self,
        websocket: ServerConnection,
        operation_id: str,
        run_id: str,
        text: str,
    ) -> None:
        reply = f"echo:{text}"
        seq = 0
        draft = ""
        try:
            for chunk in reply:
                await asyncio.sleep(self.chunk_delay)
                if self.state != "running" or self.active_run is None:
                    return
                seq += 1
                draft += chunk
                self.active_run["last_seq"] = seq
                self.active_run["draft_text"] = draft
                await send_json(
                    websocket,
                    {
                        "event": "message.delta",
                        "params": {
                            "session_id": self.session_id,
                            "run_id": run_id,
                            "seq": seq,
                            "delta": chunk,
                        },
                    },
                )
            assistant: JsonObject = {
                "id": f"msg-a-{operation_id}",
                "role": "assistant",
                "status": "completed",
                "text": reply,
            }
            self.messages.append(assistant)
            self.operations[operation_id]["status"] = "completed"
            self.active_run = None
            self.state = "idle"
            await send_json(
                websocket,
                {
                    "event": "reply.terminal",
                    "params": {
                        "session_id": self.session_id,
                        "run_id": run_id,
                        "status": "completed",
                        "message": assistant,
                    },
                },
            )
            await send_json(
                websocket,
                {
                    "event": "state.changed",
                    "params": {"session_id": self.session_id, "state": "idle"},
                },
            )
        except asyncio.CancelledError:
            return

    async def _stop(self, websocket: ServerConnection, request_id: str) -> None:
        if self.active_run is None:
            await send_json(
                websocket,
                {
                    "id": request_id,
                    "result": {
                        "session_id": self.session_id,
                        "run_id": "none",
                        "status": "idle",
                    },
                },
            )
            return
        run_id = str(self.active_run["run_id"])
        operation_id = str(self.active_run["operation_id"])
        if self._stream_task is not None:
            self._stream_task.cancel()
            self._stream_task = None
        assistant: JsonObject = {
            "id": f"msg-a-{operation_id}",
            "role": "assistant",
            "status": "cancelled",
        }
        self.messages.append(assistant)
        self.operations[operation_id]["status"] = "cancelled"
        self.active_run = None
        self.state = "idle"
        await send_json(
            websocket,
            {
                "id": request_id,
                "result": {
                    "session_id": self.session_id,
                    "run_id": run_id,
                    "status": "cancelled",
                },
            },
        )
        await send_json(
            websocket,
            {
                "event": "reply.terminal",
                "params": {
                    "session_id": self.session_id,
                    "run_id": run_id,
                    "status": "cancelled",
                    "message": assistant,
                },
            },
        )
