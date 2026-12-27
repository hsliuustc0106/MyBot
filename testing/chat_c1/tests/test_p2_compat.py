"""Old clients that omit new features keep phase-1 CHAT-C1 behaviour."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator

from testing.chat_c1.client import ChatC1Client
from testing.chat_c1.contract_support import TOKEN
from testing.chat_c1.errors import RequestTimeoutError, RpcError
from testing.chat_c1.tests.p2_support import reference_pair

ROOT = Path(__file__).resolve().parents[3]
SCHEMA_PATH = ROOT / "contracts" / "schemas" / "chat-c1.v0.schema.json"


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
                    assert exc.message == "unknown method"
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


def test_legacy_operation_get_matches_schema() -> None:
    async def body() -> None:
        async with reference_pair() as (_server, client):
            await client.request(
                "message.send",
                {
                    "session_id": client.session_id,
                    "operation_id": "op-legacy-get",
                    "text": "hello",
                },
            )
            result = await client.request(
                "operation.get",
                {"session_id": client.session_id, "operation_id": "op-legacy-get"},
            )
            schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
            assert isinstance(schema, dict)
            typed_schema = cast(dict[str, object], schema)
            wrapper: dict[str, object] = {
                "$schema": typed_schema["$schema"],
                "$defs": typed_schema["$defs"],
                "$ref": "#/$defs/OperationGetResult",
            }
            validator: Any = Draft202012Validator(wrapper)
            validator.validate(result)
            assert set(result) <= {"session_id", "operation_id", "status", "run_id", "error"}
            assert "mode" not in result
            assert "send_result" not in result
            assert "text" not in result
            assert "user_message_id" not in result

    asyncio.run(body())


def test_disconnect_does_not_break_other_client() -> None:
    async def body() -> None:
        async with reference_pair() as (server, first):
            await first.close()
            second = ChatC1Client(server.url, timeout=2.0)
            try:
                await second.connect()
                await second.open_session(TOKEN)
                sent = await second.request(
                    "message.send",
                    {
                        "session_id": second.session_id,
                        "operation_id": "op-after-drop",
                        "text": "hello",
                    },
                )
                assert sent["operation_id"] == "op-after-drop"
                terminal = None
                while terminal is None:
                    event = await second.next_event(timeout=2.0)
                    if event.get("event") == "reply.terminal":
                        terminal = event
                assert terminal is not None
            finally:
                await second.close()

    asyncio.run(body())
