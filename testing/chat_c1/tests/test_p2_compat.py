"""Old clients that omit new features keep phase-1 CHAT-C1 behaviour."""

from __future__ import annotations

import asyncio

from testing.chat_c1.errors import RequestTimeoutError, RpcError
from testing.chat_c1.tests.p2_support import reference_pair


def test_legacy_client_busy_and_unknown_methods() -> None:
    async def body() -> None:
        async with reference_pair() as (_server, client):
            assert client.features == []
            await client.request(
                "message.send",
                {
                    "session_id": client.session_id,
                    "operation_id": "op-legacy-1",
                    "text": "hello",
                },
            )
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-legacy-2",
                        "text": "again",
                    },
                )
            except RpcError as exc:
                assert exc.code == "BUSY"
            else:
                raise AssertionError("应当返回 BUSY")
            for method, params in (
                ("session.list", {}),
                ("queue.list", {"session_id": client.session_id}),
                (
                    "note.undo",
                    {
                        "session_id": client.session_id,
                        "write_id": "write-1",
                        "operation_id": "op-undo",
                    },
                ),
            ):
                try:
                    await client.request(method, params)
                except RpcError as exc:
                    assert exc.code == "INVALID"
                else:
                    raise AssertionError(f"{method} 应当要求特性协商")
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-legacy-3",
                        "text": "queued",
                        "mode": "queue",
                    },
                )
            except RpcError as exc:
                assert exc.code == "INVALID"
            else:
                raise AssertionError("未协商 turn.queue 时 mode 应当失败")

    asyncio.run(body())


def test_legacy_client_does_not_receive_new_events() -> None:
    async def body() -> None:
        async with reference_pair() as (server, client):
            await server.publish_tool_progress(
                session_id=client.session_id or "sess-1",
                run_id="run-1",
                invocation_id="inv-1",
                tool="notes_create",
                status="started",
                elapsed_ms=0,
                arguments={},
                result_summary="",
            )
            await server.publish_note_written(
                session_id=client.session_id or "sess-1",
                write_id="write-1",
                path="notes/today.md",
                summary="today",
                content="hello",
            )
            try:
                event = await client.next_event(timeout=0.3)
            except RequestTimeoutError:
                event = None
            assert event is None

    asyncio.run(body())
