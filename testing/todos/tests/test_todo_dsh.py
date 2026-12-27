"""DSH Host MCP todo tools persist across runtime restart."""

from __future__ import annotations

import asyncio
import json
import tempfile
import urllib.request
from pathlib import Path
from typing import cast

import pytest
from testing.chat_c1.client import ChatC1Client
from testing.chat_c1.contract_support import TOKEN, opened_client
from testing.fakes.llm_mock import LlmMock

from runtime.api import RuntimeConfig, assemble

pytestmark = pytest.mark.usefixtures("patched_dsh_runtime")

ADD_TOOL = "mcp__host__todo_add"
LIST_TOOL = "mcp__host__todo_list"
DONE_TOOL = "mcp__host__todo_done"
UPDATE_TOOL = "mcp__host__todo_update"


async def _wait_terminal(client: ChatC1Client, timeout: float = 20.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        remaining = deadline - asyncio.get_running_loop().time()
        event = await client.next_event(timeout=max(0.1, remaining))
        if event.get("event") == "reply.terminal":
            return
    raise TimeoutError("reply.terminal")


def _as_dict(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    typed = cast(dict[object, object], value)
    result: dict[str, object] = {}
    for key, item in typed.items():
        if isinstance(key, str):
            result[key] = item
    return result


def _tool_result_text(body: dict[str, object]) -> str:
    messages = body.get("messages")
    if not isinstance(messages, list):
        return ""
    chunks: list[str] = []
    for message in cast(list[object], messages):
        typed_message = _as_dict(message)
        if typed_message is None:
            continue
        content = typed_message.get("content")
        if not isinstance(content, list):
            continue
        for block in cast(list[object], content):
            typed_block = _as_dict(block)
            if typed_block is None or typed_block.get("type") != "tool_result":
                continue
            raw = typed_block.get("content")
            if isinstance(raw, str):
                chunks.append(raw)
            elif isinstance(raw, list):
                for part in cast(list[object], raw):
                    typed_part = _as_dict(part)
                    if typed_part is None:
                        continue
                    text = typed_part.get("text")
                    if isinstance(text, str):
                        chunks.append(text)
    return "\n".join(chunks)


def _http_todos(http_url: str) -> dict[str, object]:
    request = urllib.request.Request(
        f"{http_url}/todos?status=all",
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        loaded = json.loads(response.read().decode("utf-8"))
    typed = _as_dict(loaded)
    assert typed is not None
    return typed


def test_dsh_todo_add_done_survives_restart(llm_mock: LlmMock) -> None:
    async def body() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = RuntimeConfig(
                db_path=root / "control.sqlite",
                token=TOKEN,
                harness="dsh",
                dsh_home=root / "dsh-home",
                workspace=root / "workspace",
                llm_base_url=llm_mock.base_url,
            )
            assembled = assemble(config)
            url = await assembled.start()
            llm_mock.enqueue(
                "tool_call",
                calls=[
                    {
                        "id": "call_add",
                        "name": ADD_TOOL,
                        "input": {"title": "restart-me", "priority": "high"},
                    }
                ],
            )
            llm_mock.enqueue("success", text="added")
            client = await opened_client(url, timeout=20.0)
            todo_id = ""
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-todo-add",
                        "text": "add a todo",
                    },
                )
                await _wait_terminal(client)
                listed = await asyncio.to_thread(_http_todos, assembled.gateway.http_url)
                raw_items = listed.get("items")
                assert isinstance(raw_items, list)
                items = cast(list[object], raw_items)
                assert items
                first = _as_dict(items[0])
                assert first is not None
                assert first.get("title") == "restart-me"
                raw_id = first.get("id")
                assert isinstance(raw_id, str)
                todo_id = raw_id
                llm_mock.enqueue(
                    "tool_call",
                    calls=[
                        {
                            "id": "call_update",
                            "name": UPDATE_TOOL,
                            "input": {"id": todo_id, "title": "restart-updated"},
                        }
                    ],
                )
                llm_mock.enqueue("success", text="updated")
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-todo-update",
                        "text": "rename the todo",
                    },
                )
                await _wait_terminal(client)
                listed = await asyncio.to_thread(_http_todos, assembled.gateway.http_url)
                raw_items = listed.get("items")
                assert isinstance(raw_items, list)
                items = cast(list[object], raw_items)
                updated = _as_dict(items[0])
                assert updated is not None
                assert updated.get("title") == "restart-updated"
                llm_mock.enqueue(
                    "tool_call",
                    calls=[{"id": "call_done", "name": DONE_TOOL, "input": {"id": todo_id}}],
                )
                llm_mock.enqueue("success", text="done")
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-todo-done",
                        "text": "mark done",
                    },
                )
                await _wait_terminal(client)
                llm_mock.enqueue(
                    "tool_call",
                    calls=[{"id": "call_list", "name": LIST_TOOL, "input": {"status": "done"}}],
                )
                llm_mock.enqueue("success", text="listed")
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-todo-list",
                        "text": "list done",
                    },
                )
                await _wait_terminal(client)
                listed_text = _tool_result_text(llm_mock.requests[-1])
                assert todo_id in listed_text
                assert "restart-updated" in listed_text
                assert "done" in listed_text
            finally:
                await client.close()
                await assembled.stop()

            restarted = assemble(config)
            await restarted.start()
            try:
                listed = await asyncio.to_thread(_http_todos, restarted.gateway.http_url)
                raw_items = listed.get("items")
                assert isinstance(raw_items, list)
                items = cast(list[object], raw_items)
                match: list[dict[str, object]] = []
                for item in items:
                    typed_item = _as_dict(item)
                    if typed_item is not None and typed_item.get("id") == todo_id:
                        match.append(typed_item)
                assert match
                assert match[0].get("status") == "done"
                assert match[0].get("title") == "restart-updated"
            finally:
                await restarted.stop()

    asyncio.run(body())
