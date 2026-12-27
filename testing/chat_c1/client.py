"""Async headless WebSocket client for CHAT-C1/v0."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Mapping
from typing import cast
from urllib.parse import urlparse

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed
from websockets.typing import Origin

from testing.chat_c1.errors import (
    DisconnectedError,
    ProtocolError,
    RequestTimeoutError,
    RpcError,
    SeqGapError,
)

JsonObject = dict[str, object]
DEFAULT_ORIGIN = Origin("http://127.0.0.1")


def _origin_for_url(url: str) -> Origin:
    parsed = urlparse(url)
    host = parsed.hostname or "127.0.0.1"
    if parsed.port is None:
        return Origin(f"http://{host}")
    return Origin(f"http://{host}:{parsed.port}")


class ChatC1Client:
    """Correlate requests by id, iterate events, and recover from seq gaps."""

    def __init__(
        self,
        url: str,
        *,
        origin: Origin | None = DEFAULT_ORIGIN,
        timeout: float = 5.0,
    ) -> None:
        self._url = url
        self._origin = _origin_for_url(url) if origin == DEFAULT_ORIGIN else origin
        self._timeout = timeout
        self._ws: ClientConnection | None = None
        self._reader: asyncio.Task[None] | None = None
        self._pending: dict[str, asyncio.Future[JsonObject]] = {}
        self._events: asyncio.Queue[JsonObject | None] = asyncio.Queue()
        self._next_id = 1
        self._last_seq: dict[str, int] = {}
        self.session_id: str | None = None
        self.features: list[str] = []
        self.seq_gaps: list[SeqGapError] = []

    async def connect(self) -> None:
        self._ws = await connect(self._url, origin=self._origin)
        self._reader = asyncio.create_task(self._read_loop())

    async def close(self) -> None:
        reader = self._reader
        ws = self._ws
        self._reader = None
        self._ws = None
        if reader is not None:
            reader.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reader
        if ws is not None:
            await ws.close()
        self._fail_pending(DisconnectedError("client closed"))
        await self._events.put(None)

    async def reconnect(self) -> None:
        await self.close()
        self._events = asyncio.Queue()
        self._pending = {}
        self.reset_seq()
        await self.connect()

    def sync_seq(self, run_id: str, last_seq: int) -> None:
        self._last_seq[run_id] = last_seq

    def reset_seq(self) -> None:
        self._last_seq.clear()
        self.seq_gaps.clear()

    async def open_session(
        self,
        token: str,
        *,
        features: list[str] | None = None,
        session_id: str | None = None,
    ) -> JsonObject:
        params: JsonObject = {
            "protocol": "CHAT-C1/v0",
            "token": token,
            "features": features or [],
        }
        if session_id is not None:
            params["session_id"] = session_id
        result = await self.request("session.open", params)
        opened = result.get("session_id")
        if not isinstance(opened, str) or opened == "":
            raise ProtocolError("session.open 结果缺少 session_id")
        self.session_id = opened
        raw_features = result.get("features")
        if isinstance(raw_features, list):
            typed_features = cast(list[object], raw_features)
            self.features = [item for item in typed_features if isinstance(item, str)]
        else:
            self.features = []
        return result

    async def request(
        self,
        method: str,
        params: Mapping[str, object],
        *,
        timeout: float | None = None,
    ) -> JsonObject:
        ws = self._require_ws()
        request_id = f"c{self._next_id}"
        self._next_id += 1
        loop = asyncio.get_running_loop()
        future: asyncio.Future[JsonObject] = loop.create_future()
        self._pending[request_id] = future
        payload = {"id": request_id, "method": method, "params": dict(params)}
        await ws.send(json.dumps(payload, ensure_ascii=False))
        try:
            message = await asyncio.wait_for(future, self._deadline(timeout))
        except TimeoutError as exc:
            self._pending.pop(request_id, None)
            raise RequestTimeoutError(f"{method} 超时") from exc
        error = message.get("error")
        if isinstance(error, dict):
            typed_error = cast(dict[str, object], error)
            code = typed_error.get("code")
            text = typed_error.get("message")
            if isinstance(code, str) and isinstance(text, str):
                raise RpcError(code, text)
            raise ProtocolError("error 对象缺少 code 或 message")
        result = message.get("result")
        if not isinstance(result, dict):
            raise ProtocolError("响应缺少 result 对象")
        return cast(JsonObject, result)

    async def events(self) -> AsyncIterator[JsonObject]:
        while True:
            item = await self._events.get()
            if item is None:
                return
            yield self._consume_event(item)

    async def next_event(self, *, timeout: float | None = None) -> JsonObject:
        try:
            item = await asyncio.wait_for(self._events.get(), self._deadline(timeout))
        except TimeoutError as exc:
            raise RequestTimeoutError("等待事件超时") from exc
        if item is None:
            raise DisconnectedError("连接已关闭")
        return self._consume_event(item)

    async def send_and_collect_terminal(
        self,
        text: str,
        *,
        operation_id: str,
        timeout: float | None = None,
    ) -> tuple[JsonObject, list[JsonObject], JsonObject]:
        session_id = self._require_session()
        result = await self.request(
            "message.send",
            {"session_id": session_id, "operation_id": operation_id, "text": text},
            timeout=timeout,
        )
        deltas: list[JsonObject] = []
        deadline = self._deadline(timeout)
        while True:
            event = await self.next_event(timeout=deadline)
            name = event.get("event")
            params = event.get("params")
            if name == "message.delta" and isinstance(params, dict):
                deltas.append(event)
                continue
            if name == "reply.terminal":
                return result, deltas, event
            if name in {
                "run.started",
                "state.changed",
                "approval.requested",
                "session.status",
                "queue.updated",
                "tool.progress",
                "note.written",
            }:
                continue
            raise ProtocolError(f"未预期的事件 {name!r}")

    def _observe_seq(self, params: JsonObject) -> None:
        run_id = params.get("run_id")
        seq = params.get("seq")
        if not isinstance(run_id, str) or not isinstance(seq, int):
            raise ProtocolError("message.delta 缺少 run_id 或 seq")
        expected = self._last_seq.get(run_id, 0) + 1
        self._last_seq[run_id] = seq
        if seq != expected:
            gap = SeqGapError(run_id, expected, seq)
            self.seq_gaps.append(gap)
            raise gap

    def _consume_event(self, item: JsonObject) -> JsonObject:
        if item.get("event") == "message.delta":
            params = item.get("params")
            if isinstance(params, dict):
                self._observe_seq(cast(JsonObject, params))
        return item

    def _deadline(self, timeout: float | None) -> float:
        return self._timeout if timeout is None else timeout

    async def _read_loop(self) -> None:
        ws = self._require_ws()
        try:
            async for raw in ws:
                if not isinstance(raw, str):
                    raise ProtocolError("只接受文本帧")
                loaded = json.loads(raw)
                if not isinstance(loaded, dict):
                    raise ProtocolError("帧必须是 JSON 对象")
                message = cast(JsonObject, loaded)
                request_id = message.get("id")
                if isinstance(request_id, str) and request_id in self._pending:
                    future = self._pending.pop(request_id)
                    if not future.done():
                        future.set_result(message)
                    continue
                if "event" in message:
                    await self._events.put(message)
                    continue
                raise ProtocolError("无法关联的帧")
        except ConnectionClosed:
            self._fail_pending(DisconnectedError("websocket closed"))
            await self._events.put(None)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._fail_pending(exc)
            await self._events.put(None)

    def _fail_pending(self, error: BaseException) -> None:
        pending = list(self._pending.items())
        self._pending.clear()
        for _, future in pending:
            if not future.done():
                future.set_exception(error)

    def _require_ws(self) -> ClientConnection:
        if self._ws is None:
            raise DisconnectedError("尚未连接")
        return self._ws

    def _require_session(self) -> str:
        if self.session_id is None:
            raise ProtocolError("尚未 session.open")
        return self.session_id

    def _session(self, session_id: str | None) -> str:
        if session_id is not None:
            return session_id
        return self._require_session()

    async def list_sessions(self) -> JsonObject:
        return await self.request("session.list", {})

    async def create_session(
        self,
        operation_id: str,
        *,
        title: str | None = None,
    ) -> JsonObject:
        params: JsonObject = {"operation_id": operation_id}
        if title is not None:
            params["title"] = title
        return await self.request("session.create", params)

    async def rename_session(
        self,
        session_id: str,
        title: str,
        operation_id: str,
    ) -> JsonObject:
        return await self.request(
            "session.rename",
            {"session_id": session_id, "title": title, "operation_id": operation_id},
        )

    async def delete_session(self, session_id: str, operation_id: str) -> JsonObject:
        return await self.request(
            "session.delete",
            {"session_id": session_id, "operation_id": operation_id},
        )

    async def send_message(
        self,
        text: str,
        operation_id: str,
        *,
        session_id: str | None = None,
        mode: str | None = None,
    ) -> JsonObject:
        params: JsonObject = {
            "session_id": self._session(session_id),
            "operation_id": operation_id,
            "text": text,
        }
        if mode is not None:
            params["mode"] = mode
        return await self.request("message.send", params)

    async def list_queue(self, session_id: str | None = None) -> JsonObject:
        return await self.request("queue.list", {"session_id": self._session(session_id)})

    async def edit_queue_item(
        self,
        queue_id: str,
        text: str,
        operation_id: str,
        *,
        session_id: str | None = None,
    ) -> JsonObject:
        return await self.request(
            "queue.edit",
            {
                "session_id": self._session(session_id),
                "queue_id": queue_id,
                "operation_id": operation_id,
                "text": text,
            },
        )

    async def cancel_queue_item(
        self,
        queue_id: str,
        operation_id: str,
        *,
        session_id: str | None = None,
    ) -> JsonObject:
        return await self.request(
            "queue.cancel",
            {
                "session_id": self._session(session_id),
                "queue_id": queue_id,
                "operation_id": operation_id,
            },
        )

    async def undo_note(
        self,
        write_id: str,
        operation_id: str,
        *,
        session_id: str | None = None,
    ) -> JsonObject:
        return await self.request(
            "note.undo",
            {
                "session_id": self._session(session_id),
                "write_id": write_id,
                "operation_id": operation_id,
            },
        )
