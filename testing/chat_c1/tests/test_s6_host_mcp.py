"""S6 Host MCP tool path, approval, cancel, crash, timeout, and token scan."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import cast

import pytest

from runtime.api import RuntimeConfig, assemble
from testing.chat_c1.client import ChatC1Client
from testing.chat_c1.contract_support import TOKEN, opened_client
from testing.chat_c1.errors import RequestTimeoutError, RpcError
from testing.fakes.llm_mock import LlmMock

pytestmark = pytest.mark.usefixtures("patched_dsh_runtime")

TOOL_NAME = "mcp__host__current_datetime"
APPROVAL_TOOL = "mcp__host__needs_approval"
SLOW_TOOL = "mcp__host__slow_tool"


def _as_dict(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    typed = cast(dict[object, object], value)
    result: dict[str, object] = {}
    for key, item in typed.items():
        if isinstance(key, str):
            result[key] = item
    return result


def _tool_names(body: dict[str, object]) -> list[str]:
    tools = body.get("tools")
    if not isinstance(tools, list):
        return []
    names: list[str] = []
    for item in cast(list[object], tools):
        typed = _as_dict(item)
        if typed is None:
            continue
        name = typed.get("name")
        if isinstance(name, str):
            names.append(name)
    return names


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


async def _wait_idle(client: ChatC1Client, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snapshot = await client.request("state.sync", {"session_id": client.session_id})
        if snapshot.get("state") == "idle":
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            await client.next_event(timeout=min(0.1, remaining))
        except RequestTimeoutError:
            continue
    raise TimeoutError("idle")


def _read_bytes_if_present(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _assert_token_absent_in_tree(root: Path, token: str) -> None:
    needle = token.encode("utf-8")
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        data = _read_bytes_if_present(path)
        if data is None:
            continue
        assert needle not in data


def test_j07_datetime_tool_enters_next_model_turn(llm_mock: LlmMock) -> None:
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
                calls=[{"id": "call_dt", "name": TOOL_NAME, "input": {}}],
            )
            llm_mock.enqueue("success", text="datetime-ack")
            client = await opened_client(url, timeout=20.0)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-j07",
                        "text": "what time is it",
                    },
                )
                terminal = await _wait_terminal(client)
                follow = llm_mock.requests[-1]
                stamp = _tool_result_text(follow)
                assert stamp
                message = _as_dict(terminal.get("message"))
                assert message is not None
                assert message.get("status") == "completed"
                listed = await client.request("message.list", {"session_id": client.session_id})
                messages = listed["messages"]
                assert isinstance(messages, list)
                last = _as_dict(cast(list[object], messages)[-1])
                assert last is not None
                assert last.get("status") == "completed"
                text = last.get("text")
                assert isinstance(text, str)
                assert "datetime-ack" in text
                assert assembled.host_mcp is not None
                assert assembled.host_mcp.api.execution_count("current_datetime") == 1
            finally:
                await client.close()
                await assembled.stop()

    asyncio.run(body())


def test_two_mcp_calls_in_one_response_do_not_overlap(llm_mock: LlmMock) -> None:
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
                calls=[
                    {"id": "call_a", "name": TOOL_NAME, "input": {}},
                    {"id": "call_b", "name": TOOL_NAME, "input": {"timezone": "UTC"}},
                ],
            )
            llm_mock.enqueue("success", text="both-done")
            client = await opened_client(url, timeout=20.0)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-serial",
                        "text": "time twice",
                    },
                )
                await _wait_terminal(client)
                assert assembled.host_mcp is not None
                runs = assembled.host_mcp.api.executions()
                datetime_runs = [item for item in runs if item.name == "current_datetime"]
                assert len(datetime_runs) == 2
                first, second = datetime_runs
                assert first.ended_at <= second.started_at or second.ended_at <= first.started_at
            finally:
                await client.close()
                await assembled.stop()

    asyncio.run(body())


def test_cancel_during_slow_mcp_call_rejects_late_approval(llm_mock: LlmMock) -> None:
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
                    test_tools=True,
                )
            )
            url = await assembled.start()
            llm_mock.enqueue(
                "tool_call",
                calls=[{"id": "call_slow", "name": SLOW_TOOL, "input": {}}],
            )
            llm_mock.enqueue("success", text="should-not-need")
            client = await _open_approval_client(url)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-slow-cancel",
                        "text": "run slow",
                    },
                )
                assert assembled.host_mcp is not None
                assert assembled.host_mcp.api.wait_for_slow_start(10.0)
                stopped = await client.request("reply.stop", {"session_id": client.session_id})
                assert stopped["status"] == "cancelled"
                terminal = await _wait_terminal(client)
                assert terminal.get("status") == "cancelled"
                invocations = assembled.host_mcp.session_invocations(client.session_id or "sess-1")
                assert invocations
                invocation_id = invocations[-1].invocation_id
                with pytest.raises(RpcError) as exc:
                    await client.request(
                        "approval.resolve",
                        {
                            "session_id": client.session_id,
                            "invocation_id": invocation_id,
                            "decision": "approve",
                            "operation_id": "op-late",
                        },
                    )
                assert exc.value.code in {"INVALID", "NOT_FOUND"}
            finally:
                await client.close()
                await assembled.stop()

    asyncio.run(body())


def test_pending_approval_interrupted_rejects_late_resolve(llm_mock: LlmMock) -> None:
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
                    test_tools=True,
                )
            )
            url = await assembled.start()
            llm_mock.enqueue(
                "tool_call",
                calls=[{"id": "call_appr", "name": APPROVAL_TOOL, "input": {"note": "x"}}],
            )
            llm_mock.enqueue("success", text="need-approval")
            client = await _open_approval_client(url)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-pending",
                        "text": "need approval",
                    },
                )
                requested = await _wait_event(client, "approval.requested")
                invocation_id = requested.get("invocation_id")
                assert isinstance(invocation_id, str)
                await _wait_terminal(client)
                await client.request("history.clear", {"session_id": client.session_id})
                with pytest.raises(RpcError) as exc:
                    await client.request(
                        "approval.resolve",
                        {
                            "session_id": client.session_id,
                            "invocation_id": invocation_id,
                            "decision": "approve",
                            "operation_id": "op-late-clear",
                        },
                    )
                assert exc.value.code in {"INVALID", "NOT_FOUND"}
                row = assembled.store.get_approval(invocation_id)
                assert row is not None
                assert row.status in {"cancelled", "unknown"}
                assert assembled.host_mcp is not None
                assert assembled.host_mcp.api.needs_approval_runs() == 0
            finally:
                await client.close()
                await assembled.stop()

    asyncio.run(body())


def test_pending_approval_stop_and_close_reject_late_resolve(llm_mock: LlmMock) -> None:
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
                    test_tools=True,
                )
            )
            url = await assembled.start()
            llm_mock.enqueue(
                "tool_call",
                calls=[{"id": "call_appr", "name": APPROVAL_TOOL, "input": {"note": "s"}}],
            )
            llm_mock.enqueue("stall", after_stall="success", text="stopped")
            client = await _open_approval_client(url)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-pending-stop",
                        "text": "need approval",
                    },
                )
                requested = await _wait_event(client, "approval.requested")
                invocation_id = requested.get("invocation_id")
                assert isinstance(invocation_id, str)
                llm_mock.wait_for_request(2, timeout_s=15.0)
                stopped = await client.request("reply.stop", {"session_id": client.session_id})
                assert stopped["status"] == "cancelled"
                llm_mock.release_stall()
                with pytest.raises(RpcError) as exc:
                    await client.request(
                        "approval.resolve",
                        {
                            "session_id": client.session_id,
                            "invocation_id": invocation_id,
                            "decision": "approve",
                            "operation_id": "op-late-stop",
                        },
                    )
                assert exc.value.code in {"INVALID", "NOT_FOUND"}
            finally:
                await client.close()
                await assembled.stop()

        llm_mock.requests.clear()
        llm_mock.clear_scripts()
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
                    test_tools=True,
                )
            )
            url = await assembled.start()
            llm_mock.enqueue(
                "tool_call",
                calls=[{"id": "call_appr", "name": APPROVAL_TOOL, "input": {"note": "c"}}],
            )
            llm_mock.enqueue("success", text="need-approval")
            client = await _open_approval_client(url)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-pending-close",
                        "text": "need approval",
                    },
                )
                requested = await _wait_event(client, "approval.requested")
                invocation_id = requested.get("invocation_id")
                assert isinstance(invocation_id, str)
                await _wait_terminal(client)
                assembled.manager.close()
                row = assembled.store.get_approval(invocation_id)
                assert row is not None
                assert row.status in {"cancelled", "unknown"}
                with pytest.raises(RpcError):
                    await client.request(
                        "approval.resolve",
                        {
                            "session_id": client.session_id,
                            "invocation_id": invocation_id,
                            "decision": "approve",
                            "operation_id": "op-late-close",
                        },
                    )
            finally:
                await client.close()
                await assembled.stop()

    asyncio.run(body())


def test_approval_resolve_busy_then_idle_replay_runs_once(llm_mock: LlmMock) -> None:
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
                    test_tools=True,
                )
            )
            url = await assembled.start()
            llm_mock.enqueue(
                "tool_call",
                calls=[{"id": "call_appr", "name": APPROVAL_TOOL, "input": {"note": "z"}}],
            )
            llm_mock.enqueue("stall", after_stall="success", text="after-busy")
            client = await _open_approval_client(url)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-busy-appr",
                        "text": "approve later",
                    },
                )
                requested = await _wait_event(client, "approval.requested")
                invocation_id = requested.get("invocation_id")
                assert isinstance(invocation_id, str)
                await asyncio.to_thread(llm_mock.wait_until_stall, 15.0)
                snapshot = await client.request("state.sync", {"session_id": client.session_id})
                assert snapshot.get("state") == "running"
                with pytest.raises(RpcError) as busy:
                    await client.request(
                        "approval.resolve",
                        {
                            "session_id": client.session_id,
                            "invocation_id": invocation_id,
                            "decision": "approve",
                            "operation_id": "op-resolve-1",
                        },
                    )
                assert busy.value.code == "BUSY"
                row = assembled.store.get_approval(invocation_id)
                assert row is not None
                assert row.status == "pending_approval"
                assert assembled.host_mcp is not None
                assert assembled.host_mcp.api.needs_approval_runs() == 0
                llm_mock.release_stall()
                await _wait_terminal(client)
                await _wait_idle(client)
                resolved = await client.request(
                    "approval.resolve",
                    {
                        "session_id": client.session_id,
                        "invocation_id": invocation_id,
                        "decision": "approve",
                        "operation_id": "op-resolve-1",
                    },
                )
                replay = await client.request(
                    "approval.resolve",
                    {
                        "session_id": client.session_id,
                        "invocation_id": invocation_id,
                        "decision": "approve",
                        "operation_id": "op-resolve-1",
                    },
                )
                assert replay["result_text"] == resolved["result_text"]
                await _wait_terminal(client)
                assert assembled.host_mcp.api.needs_approval_runs() == 1
            finally:
                await client.close()
                await assembled.stop()

    asyncio.run(body())


def test_dsh_sigkill_during_mcp_call_is_unknown_without_replay(llm_mock: LlmMock) -> None:
    async def body() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "control.sqlite"
            assembled = assemble(
                RuntimeConfig(
                    db_path=db_path,
                    token=TOKEN,
                    harness="dsh",
                    dsh_home=root / "dsh-home",
                    workspace=root / "workspace",
                    llm_base_url=llm_mock.base_url,
                    test_tools=True,
                )
            )
            url = await assembled.start()
            llm_mock.enqueue(
                "tool_call",
                calls=[{"id": "call_slow", "name": SLOW_TOOL, "input": {}}],
            )
            client = await opened_client(url, timeout=20.0)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-kill",
                        "text": "slow",
                    },
                )
                assert assembled.host_mcp is not None
                assert assembled.host_mcp.api.wait_for_slow_start(10.0)
                pid = getattr(assembled.harness, "pid", None)
                assert isinstance(pid, int)
                os.kill(pid, signal.SIGKILL)
                terminal = await _wait_terminal(client, timeout=20.0)
                assert terminal.get("status") == "unknown"
                count = assembled.host_mcp.api.execution_count("slow_tool")
                time.sleep(0.2)
                assert assembled.host_mcp.api.execution_count("slow_tool") == count
            finally:
                await client.close()
                await assembled.stop()

    asyncio.run(body())


def test_token_does_not_persist_in_dsh_home_or_sqlite(llm_mock: LlmMock) -> None:
    async def body() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "control.sqlite"
            dsh_home = root / "dsh-home"
            assembled = assemble(
                RuntimeConfig(
                    db_path=db_path,
                    token=TOKEN,
                    harness="dsh",
                    dsh_home=dsh_home,
                    workspace=root / "workspace",
                    llm_base_url=llm_mock.base_url,
                )
            )
            url = await assembled.start()
            llm_mock.enqueue(
                "tool_call",
                calls=[{"id": "call_dt", "name": TOOL_NAME, "input": {}}],
            )
            llm_mock.enqueue("success", text="scanned")
            client = await opened_client(url, timeout=20.0)
            token = ""
            try:
                session_id = client.session_id or "sess-1"
                assert assembled.host_mcp is not None
                token = assembled.host_mcp.current_token(session_id)
                assert token
                await client.request(
                    "message.send",
                    {
                        "session_id": session_id,
                        "operation_id": "op-scan",
                        "text": "time",
                    },
                )
                await _wait_terminal(client)
                await client.request("history.clear", {"session_id": session_id})
            finally:
                await client.close()
                await assembled.stop()
            assert token
            blob = db_path.read_bytes()
            wal = Path(str(db_path) + "-wal")
            wal_bytes = _read_bytes_if_present(wal)
            if wal_bytes is not None:
                blob += wal_bytes
            assert token.encode("utf-8") not in blob
            _assert_token_absent_in_tree(dsh_home, token)
            conn = sqlite3.connect(db_path)
            try:
                dump = "\n".join(conn.iterdump())
            finally:
                conn.close()
            assert token not in dump

    asyncio.run(body())


def test_tool_list_exact_sets_and_empty_without_host_mcp(llm_mock: LlmMock) -> None:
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
            llm_mock.enqueue("success", text="listed")
            client = await opened_client(url, timeout=20.0)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-list",
                        "text": "tools",
                    },
                )
                await _wait_terminal(client)
                assert set(_tool_names(llm_mock.requests[-1])) == {
                    TOOL_NAME,
                    "mcp__host__web_search",
                    "mcp__host__web_fetch",
                    "mcp__host__todo_list",
                    "mcp__host__todo_add",
                    "mcp__host__todo_update",
                    "mcp__host__todo_done",
                    "mcp__host__todo_delete",
                    "mcp__host__notes_list",
                    "mcp__host__notes_search",
                    "mcp__host__notes_read",
                    "mcp__host__notes_create",
                    "mcp__host__notes_update",
                    "mcp__host__notes_delete",
                    "mcp__host__doc_list",
                    "mcp__host__doc_read_pages",
                }
                assert assembled.host_mcp is not None
                assert assembled.host_mcp.list_tool_names() == (
                    "current_datetime",
                    "web_search",
                    "web_fetch",
                    "todo_list",
                    "todo_add",
                    "todo_update",
                    "todo_done",
                    "todo_delete",
                    "notes_list",
                    "notes_search",
                    "notes_read",
                    "notes_create",
                    "notes_update",
                    "notes_delete",
                    "doc_list",
                    "doc_read_pages",
                )
            finally:
                await client.close()
                await assembled.stop()

        llm_mock.requests.clear()
        llm_mock.clear_scripts()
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
                    test_tools=True,
                )
            )
            url = await assembled.start()
            llm_mock.enqueue("success", text="listed-test")
            client = await opened_client(url, timeout=20.0)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-list-test",
                        "text": "tools",
                    },
                )
                await _wait_terminal(client)
                assert set(_tool_names(llm_mock.requests[-1])) == {
                    TOOL_NAME,
                    "mcp__host__web_search",
                    "mcp__host__web_fetch",
                    "mcp__host__todo_list",
                    "mcp__host__todo_add",
                    "mcp__host__todo_update",
                    "mcp__host__todo_done",
                    "mcp__host__todo_delete",
                    "mcp__host__notes_list",
                    "mcp__host__notes_search",
                    "mcp__host__notes_read",
                    "mcp__host__notes_create",
                    "mcp__host__notes_update",
                    "mcp__host__notes_delete",
                    "mcp__host__doc_list",
                    "mcp__host__doc_read_pages",
                    APPROVAL_TOOL,
                    SLOW_TOOL,
                }
            finally:
                await client.close()
                await assembled.stop()

        llm_mock.requests.clear()
        llm_mock.clear_scripts()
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
                    enable_host_mcp=False,
                )
            )
            url = await assembled.start()
            llm_mock.enqueue("success", text="no-mcp")
            client = await opened_client(url, timeout=20.0)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-no-mcp",
                        "text": "tools",
                    },
                )
                await _wait_terminal(client)
                assert _tool_names(llm_mock.requests[-1]) == []
            finally:
                await client.close()
                await assembled.stop()

    asyncio.run(body())


def test_needs_approval_returns_pending_then_continuation(llm_mock: LlmMock) -> None:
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
                    test_tools=True,
                )
            )
            url = await assembled.start()
            llm_mock.enqueue(
                "tool_call",
                calls=[{"id": "call_appr", "name": APPROVAL_TOOL, "input": {"note": "go"}}],
            )
            llm_mock.enqueue("success", text="waiting-approval")
            llm_mock.enqueue("success", text="continued-approved:go:1")
            client = await _open_approval_client(url)
            try:
                started = time.monotonic()
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-appr",
                        "text": "please approve",
                    },
                )
                requested = await _wait_event(client, "approval.requested")
                invocation_id = requested.get("invocation_id")
                assert isinstance(invocation_id, str)
                await _wait_terminal(client)
                assert time.monotonic() - started < 60
                resolved = await client.request(
                    "approval.resolve",
                    {
                        "session_id": client.session_id,
                        "invocation_id": invocation_id,
                        "decision": "approve",
                        "operation_id": "op-resolve-ok",
                    },
                )
                replay = await client.request(
                    "approval.resolve",
                    {
                        "session_id": client.session_id,
                        "invocation_id": invocation_id,
                        "decision": "approve",
                        "operation_id": "op-resolve-ok",
                    },
                )
                assert replay["status"] == resolved["status"]
                assert replay["run_id"] == resolved["run_id"]
                with pytest.raises(RpcError) as conflict:
                    await client.request(
                        "approval.resolve",
                        {
                            "session_id": client.session_id,
                            "invocation_id": invocation_id,
                            "decision": "deny",
                            "operation_id": "op-resolve-ok",
                        },
                    )
                assert conflict.value.code == "CONFLICT"
                terminal = await _wait_terminal(client)
                message = _as_dict(terminal.get("message"))
                assert message is not None
                text = message.get("text")
                assert isinstance(text, str)
                assert "approved:go:1" in text or "continued-approved:go:1" in text
                assert assembled.host_mcp is not None
                assert assembled.host_mcp.api.needs_approval_runs() == 1
            finally:
                await client.close()
                await assembled.stop()

    asyncio.run(body())


def test_slow_tool_timeout_is_reported_and_late_approval_rejected(llm_mock: LlmMock) -> None:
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
                    test_tools=True,
                )
            )
            url = await assembled.start()
            llm_mock.enqueue(
                "tool_call",
                calls=[{"id": "call_slow", "name": SLOW_TOOL, "input": {}}],
            )
            llm_mock.enqueue("success", text="after-timeout")
            client = await _open_approval_client(url)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-timeout",
                        "text": "wait",
                    },
                )
                await _wait_terminal(client, timeout=90.0)
                follow = llm_mock.requests[-1]
                blob = json.dumps(follow)
                assert "MCP_TIMEOUT" in blob or "timeout" in blob.lower()
                assert assembled.host_mcp is not None
                invocations = assembled.host_mcp.session_invocations(client.session_id or "sess-1")
                assert invocations
                with pytest.raises(RpcError):
                    await client.request(
                        "approval.resolve",
                        {
                            "session_id": client.session_id,
                            "invocation_id": invocations[-1].invocation_id,
                            "decision": "approve",
                            "operation_id": "op-late-timeout",
                        },
                    )
            finally:
                await client.close()
                await assembled.stop()

    asyncio.run(body())
