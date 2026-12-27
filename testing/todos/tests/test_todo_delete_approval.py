"""DSH todo_delete requires approval; deny has no delete side effect."""

from __future__ import annotations

import asyncio
import json
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import cast

import pytest
from testing.chat_c1.client import ChatC1Client
from testing.chat_c1.contract_support import TOKEN
from testing.fakes.llm_mock import LlmMock

from runtime.api import RuntimeConfig, assemble

pytestmark = pytest.mark.usefixtures("patched_dsh_runtime")

ADD_TOOL = "mcp__host__todo_add"
DELETE_TOOL = "mcp__host__todo_delete"


def _as_dict(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    typed = cast(dict[object, object], value)
    result: dict[str, object] = {}
    for key, item in typed.items():
        if isinstance(key, str):
            result[key] = item
    return result


async def _open_approval_client(url: str) -> ChatC1Client:
    client = ChatC1Client(url, timeout=20.0)
    await client.connect()
    await client.open_session(TOKEN, features=["host.approval"])
    return client


async def _wait_event(client: ChatC1Client, name: str, timeout: float = 20.0) -> dict[str, object]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        event = await client.next_event(timeout=max(0.1, deadline - time.monotonic()))
        if event.get("event") == name:
            params = event.get("params")
            typed = _as_dict(params)
            return {} if typed is None else typed
    raise TimeoutError(name)


async def _wait_terminal(client: ChatC1Client, timeout: float = 20.0) -> dict[str, object]:
    return await _wait_event(client, "reply.terminal", timeout=timeout)


def _http_todos(http_url: str) -> list[object]:
    request = urllib.request.Request(
        f"{http_url}/todos?status=all",
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        loaded = json.loads(response.read().decode("utf-8"))
    typed = _as_dict(loaded)
    assert typed is not None
    items = typed.get("items")
    assert isinstance(items, list)
    return cast(list[object], items)


def test_dsh_todo_delete_deny_and_approve(llm_mock: LlmMock) -> None:
    async def body() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assembled = assemble(
                RuntimeConfig(
                    db_path=root / "control.sqlite",
                    token=TOKEN,
                    harness="dsh",
                    dsh_home=root / "dsh-home",
                    workspace=root / "workspace",
                    llm_base_url=llm_mock.base_url,
                )
            )
            url = await assembled.start()
            llm_mock.enqueue(
                "tool_call",
                calls=[{"id": "call_add", "name": ADD_TOOL, "input": {"title": "hold-me"}}],
            )
            llm_mock.enqueue("success", text="added")
            client = await _open_approval_client(url)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-add",
                        "text": "add",
                    },
                )
                await _wait_terminal(client)
                items = await asyncio.to_thread(_http_todos, assembled.gateway.http_url)
                first = _as_dict(items[0])
                assert first is not None
                todo_id = first.get("id")
                assert isinstance(todo_id, str)

                llm_mock.enqueue(
                    "tool_call",
                    calls=[{"id": "call_del", "name": DELETE_TOOL, "input": {"id": todo_id}}],
                )
                llm_mock.enqueue("success", text="waiting-delete")
                llm_mock.enqueue("success", text="delete-denied")
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-del-deny",
                        "text": "delete it",
                    },
                )
                requested = await _wait_event(client, "approval.requested")
                invocation_id = requested.get("invocation_id")
                assert isinstance(invocation_id, str)
                await _wait_terminal(client)
                still = await asyncio.to_thread(_http_todos, assembled.gateway.http_url)
                assert any(
                    (typed := _as_dict(item)) is not None and typed.get("id") == todo_id
                    for item in still
                )
                await client.request(
                    "approval.resolve",
                    {
                        "session_id": client.session_id,
                        "invocation_id": invocation_id,
                        "decision": "deny",
                        "operation_id": "op-deny",
                    },
                )
                await _wait_terminal(client)
                after_deny = await asyncio.to_thread(_http_todos, assembled.gateway.http_url)
                assert any(
                    (typed := _as_dict(item)) is not None and typed.get("id") == todo_id
                    for item in after_deny
                )

                llm_mock.enqueue(
                    "tool_call",
                    calls=[{"id": "call_del2", "name": DELETE_TOOL, "input": {"id": todo_id}}],
                )
                llm_mock.enqueue("success", text="waiting-delete-2")
                llm_mock.enqueue("success", text="delete-approved")
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-del-approve",
                        "text": "delete again",
                    },
                )
                requested = await _wait_event(client, "approval.requested")
                invocation_id = requested.get("invocation_id")
                assert isinstance(invocation_id, str)
                await _wait_terminal(client)
                pending_items = await asyncio.to_thread(_http_todos, assembled.gateway.http_url)
                assert any(
                    (typed := _as_dict(item)) is not None and typed.get("id") == todo_id
                    for item in pending_items
                )
                await client.request(
                    "approval.resolve",
                    {
                        "session_id": client.session_id,
                        "invocation_id": invocation_id,
                        "decision": "approve",
                        "operation_id": "op-approve",
                    },
                )
                await _wait_terminal(client)
                after_approve = await asyncio.to_thread(_http_todos, assembled.gateway.http_url)
                assert all(
                    (typed := _as_dict(item)) is None or typed.get("id") != todo_id
                    for item in after_approve
                )
            finally:
                await client.close()
                await assembled.stop()

    asyncio.run(body())
