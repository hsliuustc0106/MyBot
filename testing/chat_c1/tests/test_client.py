"""Headless client unit tests against a scripted fake WebSocket server."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from websockets.asyncio.server import ServerConnection

from testing.chat_c1.client import ChatC1Client
from testing.chat_c1.errors import RequestTimeoutError, SeqGapError
from testing.chat_c1.fake_server import FakeChatServer, send_json

JsonObject = dict[str, object]
Handler = Callable[[JsonObject, ServerConnection], Awaitable[None]]


async def _with_server(
    handler: Handler,
    body: Callable[[ChatC1Client, FakeChatServer], Awaitable[None]],
) -> None:
    server = FakeChatServer()
    server.set_handler(handler)
    url = await server.start()
    client = ChatC1Client(url, timeout=1.0)
    try:
        await client.connect()
        await body(client, server)
    finally:
        await client.close()
        await server.stop()


def test_seven_methods_round_trip() -> None:
    async def handler(message: JsonObject, websocket: ServerConnection) -> None:
        method = message.get("method")
        request_id = message.get("id")
        results: dict[str, JsonObject] = {
            "session.open": {
                "protocol": "CHAT-C1/v0",
                "session_id": "sess-1",
                "features": [],
            },
            "message.list": {"session_id": "sess-1", "messages": []},
            "message.send": {
                "session_id": "sess-1",
                "operation_id": "op-1",
                "user_message_id": "msg-u1",
                "run_id": "run-1",
            },
            "reply.stop": {"session_id": "sess-1", "run_id": "run-1", "status": "cancelled"},
            "operation.get": {
                "session_id": "sess-1",
                "operation_id": "op-1",
                "status": "completed",
            },
            "state.sync": {
                "session_id": "sess-1",
                "state": "idle",
                "active_run": None,
                "last_message_id": None,
            },
            "history.clear": {"session_id": "sess-1"},
        }
        assert isinstance(method, str)
        await send_json(websocket, {"id": request_id, "result": results[method]})

    async def body(client: ChatC1Client, server: FakeChatServer) -> None:
        opened = await client.open_session("local-dev-token")
        assert opened["session_id"] == "sess-1"
        assert server.origin == "http://127.0.0.1"
        assert server.received[0]["params"] == {
            "protocol": "CHAT-C1/v0",
            "token": "local-dev-token",
            "features": [],
        }
        session_id = "sess-1"
        await client.request("message.list", {"session_id": session_id})
        await client.request(
            "message.send",
            {"session_id": session_id, "operation_id": "op-1", "text": "hello"},
        )
        await client.request("reply.stop", {"session_id": session_id})
        await client.request(
            "operation.get",
            {"session_id": session_id, "operation_id": "op-1"},
        )
        await client.request("state.sync", {"session_id": session_id})
        await client.request("history.clear", {"session_id": session_id})
        methods = [item.get("method") for item in server.received]
        assert methods == [
            "session.open",
            "message.list",
            "message.send",
            "reply.stop",
            "operation.get",
            "state.sync",
            "history.clear",
        ]

    asyncio.run(_with_server(handler, body))


def test_four_events_and_send_and_collect_terminal() -> None:
    async def handler(message: JsonObject, websocket: ServerConnection) -> None:
        method = message.get("method")
        request_id = message.get("id")
        if method == "session.open":
            await send_json(
                websocket,
                {
                    "id": request_id,
                    "result": {
                        "protocol": "CHAT-C1/v0",
                        "session_id": "sess-1",
                        "features": [],
                    },
                },
            )
            return
        await send_json(
            websocket,
            {
                "id": request_id,
                "result": {
                    "session_id": "sess-1",
                    "operation_id": "op-1",
                    "user_message_id": "msg-u1",
                    "run_id": "run-1",
                },
            },
        )
        await send_json(
            websocket,
            {
                "event": "run.started",
                "params": {
                    "session_id": "sess-1",
                    "run_id": "run-1",
                    "operation_id": "op-1",
                },
            },
        )
        await send_json(
            websocket,
            {
                "event": "message.delta",
                "params": {
                    "session_id": "sess-1",
                    "run_id": "run-1",
                    "seq": 1,
                    "delta": "h",
                },
            },
        )
        await send_json(
            websocket,
            {
                "event": "reply.terminal",
                "params": {
                    "session_id": "sess-1",
                    "run_id": "run-1",
                    "status": "completed",
                    "message": {
                        "id": "msg-a1",
                        "role": "assistant",
                        "status": "completed",
                        "text": "h",
                    },
                },
            },
        )
        await send_json(
            websocket,
            {
                "event": "state.changed",
                "params": {"session_id": "sess-1", "state": "idle"},
            },
        )

    async def body(client: ChatC1Client, _server: FakeChatServer) -> None:
        await client.open_session("local-dev-token")
        result, deltas, terminal = await client.send_and_collect_terminal(
            "hello",
            operation_id="op-1",
        )
        assert result["run_id"] == "run-1"
        assert len(deltas) == 1
        assert terminal["event"] == "reply.terminal"
        leftover = await client.next_event()
        assert leftover["event"] == "state.changed"

    asyncio.run(_with_server(handler, body))


def test_seq_gap_is_reported() -> None:
    async def handler(message: JsonObject, websocket: ServerConnection) -> None:
        request_id = message.get("id")
        if message.get("method") == "session.open":
            await send_json(
                websocket,
                {
                    "id": request_id,
                    "result": {
                        "protocol": "CHAT-C1/v0",
                        "session_id": "sess-1",
                        "features": [],
                    },
                },
            )
            return
        await send_json(
            websocket,
            {
                "id": request_id,
                "result": {
                    "session_id": "sess-1",
                    "operation_id": "op-1",
                    "user_message_id": "msg-u1",
                    "run_id": "run-1",
                },
            },
        )
        await send_json(
            websocket,
            {
                "event": "message.delta",
                "params": {
                    "session_id": "sess-1",
                    "run_id": "run-1",
                    "seq": 2,
                    "delta": "x",
                },
            },
        )

    async def body(client: ChatC1Client, _server: FakeChatServer) -> None:
        await client.open_session("local-dev-token")
        try:
            await client.send_and_collect_terminal("hello", operation_id="op-1")
        except SeqGapError as exc:
            assert exc.expected == 1
            assert exc.actual == 2
        else:
            raise AssertionError("应当报告 seq 缺口")
        assert client.seq_gaps
        assert client.seq_gaps[0].actual == 2

    asyncio.run(_with_server(handler, body))


def test_request_timeout() -> None:
    async def handler(_message: JsonObject, _websocket: ServerConnection) -> None:
        await asyncio.sleep(2)

    async def body(client: ChatC1Client, _server: FakeChatServer) -> None:
        try:
            await client.open_session("local-dev-token")
        except RequestTimeoutError:
            return
        raise AssertionError("应当超时")

    asyncio.run(_with_server(handler, body))


def test_reconnect_opens_a_new_socket() -> None:
    opens = {"count": 0}

    async def handler(message: JsonObject, websocket: ServerConnection) -> None:
        if message.get("method") == "session.open":
            opens["count"] += 1
            await send_json(
                websocket,
                {
                    "id": message.get("id"),
                    "result": {
                        "protocol": "CHAT-C1/v0",
                        "session_id": "sess-1",
                        "features": [],
                    },
                },
            )

    async def body(client: ChatC1Client, _server: FakeChatServer) -> None:
        await client.open_session("local-dev-token")
        await client.reconnect()
        await client.open_session("local-dev-token", session_id="sess-1")
        assert opens["count"] == 2
        assert client.session_id == "sess-1"

    asyncio.run(_with_server(handler, body))
