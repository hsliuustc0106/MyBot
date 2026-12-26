"""Scripted fake WebSocket server for CHAT-C1 client unit tests."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Sequence
from typing import cast

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.http11 import Request

JsonObject = dict[str, object]
Handler = Callable[[JsonObject, ServerConnection], Awaitable[None]]


class FakeChatServer:
    """Accept one client and reply with a scripted sequence of frames."""

    def __init__(self, script: Sequence[JsonObject] | None = None) -> None:
        self._script = list(script or [])
        self._server: Server | None = None
        self.received: list[JsonObject] = []
        self.origin: str | None = None
        self.url = ""
        self._handler: Handler | None = None

    def set_handler(self, handler: Handler) -> None:
        self._handler = handler

    async def start(self) -> str:
        self._server = await serve(
            self._on_client,
            "127.0.0.1",
            0,
            process_request=self._capture_origin,
        )
        sockets = self._server.sockets
        if not sockets:
            raise RuntimeError("fake server 没有监听套接字")
        port = sockets[0].getsockname()[1]
        self.url = f"ws://127.0.0.1:{port}"
        return self.url

    def _capture_origin(self, connection: ServerConnection, request: Request) -> None:
        del connection
        origin = request.headers.get("Origin")
        self.origin = origin if isinstance(origin, str) else None
        return None

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _on_client(self, websocket: ServerConnection) -> None:
        async for raw in websocket:
            if not isinstance(raw, str):
                continue
            loaded = json.loads(raw)
            if not isinstance(loaded, dict):
                continue
            message = cast(JsonObject, loaded)
            self.received.append(message)
            if self._handler is not None:
                await self._handler(message, websocket)
                continue
            request_id = message.get("id")
            if self._script:
                frame = dict(self._script.pop(0))
                if "id" not in frame and isinstance(request_id, str) and "event" not in frame:
                    frame["id"] = request_id
                await websocket.send(json.dumps(frame, ensure_ascii=False))
                while self._script and "event" in self._script[0]:
                    event = self._script.pop(0)
                    await websocket.send(json.dumps(event, ensure_ascii=False))
                    await asyncio.sleep(0)


async def send_json(websocket: ServerConnection, payload: JsonObject) -> None:
    await websocket.send(json.dumps(payload, ensure_ascii=False))
