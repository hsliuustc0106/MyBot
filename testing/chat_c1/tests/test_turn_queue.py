"""turn.queue accepts queued sends, edits, cancels, and interrupt resend."""

from __future__ import annotations

import asyncio
from typing import cast

from testing.chat_c1.errors import RpcError
from testing.chat_c1.tests.p2_support import reference_pair

JsonObject = dict[str, object]


def test_queue_edit_cancel_and_auto_start() -> None:
    async def body() -> None:
        async with reference_pair(features=["turn.queue"]) as (server, client):
            server.chunk_delay = 0.05
            await client.send_message("first", "op-run-1")
            queued = await client.send_message("second", "op-run-2", mode="queue")
            assert queued["status"] == "queued"
            queue_id = queued["queue_id"]
            assert isinstance(queue_id, str)
            listed = await client.list_queue()
            items = listed["items"]
            assert isinstance(items, list)
            first_item = cast(JsonObject, items[0])
            assert first_item["text"] == "second"
            edited = await client.edit_queue_item(queue_id, "second-edited", "op-edit-1")
            item = edited["item"]
            assert isinstance(item, dict)
            typed_item = cast(JsonObject, item)
            assert typed_item["text"] == "second-edited"
            extra = await client.send_message("third", "op-run-3", mode="queue")
            extra_id = extra["queue_id"]
            assert isinstance(extra_id, str)
            cancelled = await client.cancel_queue_item(extra_id, "op-cancel-1")
            assert cancelled["queue_id"] == extra_id
            history = await client.request("message.list", {"session_id": client.session_id})
            messages = history["messages"]
            assert isinstance(messages, list)
            typed_messages = cast(list[object], messages)
            texts = [
                cast(JsonObject, entry).get("text")
                for entry in typed_messages
                if isinstance(entry, dict)
            ]
            assert "second-edited" not in texts
            terminal: JsonObject | None = None
            deadline = asyncio.get_running_loop().time() + 3.0
            saw_queued_run = False
            while asyncio.get_running_loop().time() < deadline:
                event = await client.next_event(timeout=1.0)
                name = event.get("event")
                params = event.get("params")
                if name == "reply.terminal" and isinstance(params, dict):
                    typed_params = cast(JsonObject, params)
                    terminal = typed_params
                    if typed_params.get("status") == "completed":
                        message = typed_params.get("message")
                        if isinstance(message, dict):
                            typed_message = cast(JsonObject, message)
                            if typed_message.get("text") == "echo:first":
                                continue
                            if typed_message.get("text") == "echo:second-edited":
                                saw_queued_run = True
                                break
            assert terminal is not None
            assert saw_queued_run
            history_after = await client.request("message.list", {"session_id": client.session_id})
            after_messages = history_after["messages"]
            assert isinstance(after_messages, list)
            typed_after = cast(list[object], after_messages)
            after_texts = [
                cast(JsonObject, entry).get("text")
                for entry in typed_after
                if isinstance(entry, dict)
            ]
            assert "second-edited" in after_texts
            assert "third" not in after_texts

    asyncio.run(body())


def test_interrupt_cancels_without_partial_text() -> None:
    async def body() -> None:
        async with reference_pair(features=["turn.queue"]) as (server, client):
            server.chunk_delay = 0.05
            await client.send_message("slow", "op-slow")
            interrupted = await client.send_message("fast", "op-fast", mode="interrupt")
            assert interrupted["run_id"] == "run-op-fast"
            cancelled: JsonObject | None = None
            completed: JsonObject | None = None
            deadline = asyncio.get_running_loop().time() + 3.0
            while asyncio.get_running_loop().time() < deadline:
                event = await client.next_event(timeout=1.0)
                if event.get("event") != "reply.terminal":
                    continue
                params = event.get("params")
                if not isinstance(params, dict):
                    continue
                typed_params = cast(JsonObject, params)
                if typed_params.get("status") == "cancelled":
                    cancelled = typed_params
                    message = typed_params.get("message")
                    assert isinstance(message, dict)
                    typed_message = cast(JsonObject, message)
                    assert "text" not in typed_message
                if typed_params.get("status") == "completed":
                    completed = typed_params
                    break
            assert cancelled is not None
            assert completed is not None
            history = await client.request("message.list", {"session_id": client.session_id})
            messages = history["messages"]
            assert isinstance(messages, list)
            typed_messages = cast(list[object], messages)
            assistant = [
                cast(JsonObject, entry)
                for entry in typed_messages
                if isinstance(entry, dict) and cast(JsonObject, entry).get("role") == "assistant"
            ]
            assert assistant[0]["status"] == "cancelled"
            assert "text" not in assistant[0]
            assert assistant[-1]["status"] == "completed"
            assert assistant[-1]["text"] == "echo:fast"

    asyncio.run(body())


def test_busy_without_mode_still_busy_when_queue_negotiated() -> None:
    async def body() -> None:
        async with reference_pair(features=["turn.queue"]) as (_server, client):
            await client.send_message("first", "op-busy-1")
            try:
                await client.send_message("second", "op-busy-2")
            except RpcError as exc:
                assert exc.code == "BUSY"
            else:
                raise AssertionError("省略 mode 时忙会话仍应返回 BUSY")

    asyncio.run(body())
