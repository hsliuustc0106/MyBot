"""CHAT-C1 contract cases run against both harness_fake and real DSH."""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import cast

import pytest

from testing.chat_c1.contract_support import (
    HarnessKind,
    contract_target,
    kill_gateway,
    opened_client,
    spawn_gateway,
)
from testing.chat_c1.errors import DisconnectedError, RequestTimeoutError, RpcError
from testing.fakes.harness_fake import ScriptName
from testing.fakes.llm_mock import LlmMock

pytestmark = pytest.mark.usefixtures("patched_dsh_runtime")

HARNESSES: tuple[HarnessKind, ...] = ("fake", "dsh")


def _timeout(harness: HarnessKind) -> float:
    return 15.0 if harness == "dsh" else 5.0


@asynccontextmanager
async def _target(
    harness: HarnessKind,
    script: ScriptName,
    llm_mock: LlmMock,
) -> AsyncGenerator[str]:
    mock = llm_mock if harness == "dsh" else None
    async with contract_target(script, harness=harness, llm_mock=mock) as (url, _server):
        yield url


@pytest.mark.parametrize("harness", HARNESSES)
def test_dual_contract_send(harness: HarnessKind, llm_mock: LlmMock) -> None:
    async def body() -> None:
        async with _target(harness, "reply", llm_mock) as url:
            client = await opened_client(url, timeout=_timeout(harness))
            try:
                _result, _deltas, terminal = await client.send_and_collect_terminal(
                    "hello",
                    operation_id="op-send",
                )
                params = terminal["params"]
                assert isinstance(params, dict)
                assert params["status"] == "completed"
                listed = await client.request(
                    "message.list",
                    {"session_id": client.session_id},
                )
                messages = listed["messages"]
                assert isinstance(messages, list)
                assert messages[0]["role"] == "user"
                assert messages[-1]["status"] == "completed"
            finally:
                await client.close()

    asyncio.run(body())


@pytest.mark.parametrize("harness", HARNESSES)
def test_dual_contract_idempotent_resend(harness: HarnessKind, llm_mock: LlmMock) -> None:
    async def body() -> None:
        async with _target(harness, "reply", llm_mock) as url:
            client = await opened_client(url, timeout=_timeout(harness))
            try:
                first, _deltas, _terminal = await client.send_and_collect_terminal(
                    "hello",
                    operation_id="op-idem",
                )
                second = await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-idem",
                        "text": "hello",
                    },
                )
                assert second["user_message_id"] == first["user_message_id"]
                assert second["run_id"] == first["run_id"]
            finally:
                await client.close()

    asyncio.run(body())


@pytest.mark.parametrize("harness", HARNESSES)
def test_dual_contract_conflict(harness: HarnessKind, llm_mock: LlmMock) -> None:
    async def body() -> None:
        async with _target(harness, "reply", llm_mock) as url:
            client = await opened_client(url, timeout=_timeout(harness))
            try:
                await client.send_and_collect_terminal("hello", operation_id="op-conflict")
                try:
                    await client.request(
                        "message.send",
                        {
                            "session_id": client.session_id,
                            "operation_id": "op-conflict",
                            "text": "different",
                        },
                    )
                except RpcError as exc:
                    assert exc.code == "CONFLICT"
                else:
                    raise AssertionError("应当返回 CONFLICT")
            finally:
                await client.close()

    asyncio.run(body())


@pytest.mark.parametrize("harness", HARNESSES)
def test_dual_contract_stop_mid_stream(harness: HarnessKind, llm_mock: LlmMock) -> None:
    async def body() -> None:
        async with _target(harness, "stall", llm_mock) as url:
            client = await opened_client(url, timeout=_timeout(harness))
            try:
                sent = await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-stop",
                        "text": "hello",
                    },
                )
                if harness == "dsh":
                    llm_mock.wait_for_request(1, timeout_s=15)
                first = await client.next_event()
                assert first["event"] in {"run.started", "message.delta", "state.changed"}
                stopped = await client.request(
                    "reply.stop",
                    {"session_id": client.session_id, "run_id": sent["run_id"]},
                )
                assert stopped["status"] == "cancelled"
                terminal = None
                for _ in range(12):
                    event = await client.next_event()
                    if event.get("event") == "reply.terminal":
                        terminal = event
                        break
                assert terminal is not None
                raw_params = terminal["params"]
                assert isinstance(raw_params, dict)
                params = cast(dict[str, object], raw_params)
                assert params["status"] == "cancelled"
                message = params["message"]
                assert isinstance(message, dict)
                typed_message = cast(dict[str, object], message)
                assert "text" not in typed_message
            finally:
                if harness == "dsh":
                    llm_mock.release_stall()
                await client.close()

    asyncio.run(body())


@pytest.mark.parametrize("harness", HARNESSES)
def test_dual_contract_reconnect(harness: HarnessKind, llm_mock: LlmMock) -> None:
    async def body() -> None:
        async with _target(harness, "stall", llm_mock) as url:
            client = await opened_client(url, timeout=_timeout(harness))
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-re",
                        "text": "hello",
                    },
                )
                if harness == "dsh":
                    llm_mock.wait_for_request(1, timeout_s=15)
                session_id = client.session_id
                await client.reconnect()
                await client.open_session("local-dev-token", session_id=session_id)
                synced = await client.request("state.sync", {"session_id": session_id})
                assert synced["session_id"] == session_id
                assert synced["state"] in {"idle", "running"}
                assert "active_run" in synced
                assert "last_message_id" in synced
                await client.request("reply.stop", {"session_id": session_id})
            finally:
                if harness == "dsh":
                    llm_mock.release_stall()
                await client.close()

    asyncio.run(body())


@pytest.mark.parametrize("harness", HARNESSES)
def test_dual_contract_busy(harness: HarnessKind, llm_mock: LlmMock) -> None:
    async def body() -> None:
        async with _target(harness, "stall", llm_mock) as url:
            client = await opened_client(url, timeout=_timeout(harness))
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-busy-1",
                        "text": "hello",
                    },
                )
                if harness == "dsh":
                    llm_mock.wait_for_request(1, timeout_s=15)
                try:
                    await client.request(
                        "message.send",
                        {
                            "session_id": client.session_id,
                            "operation_id": "op-busy-2",
                            "text": "again",
                        },
                    )
                except RpcError as exc:
                    assert exc.code == "BUSY"
                else:
                    raise AssertionError("应当返回 BUSY")
                await client.request("reply.stop", {"session_id": client.session_id})
            finally:
                if harness == "dsh":
                    llm_mock.release_stall()
                await client.close()

    asyncio.run(body())


@pytest.mark.parametrize("harness", HARNESSES)
def test_dual_contract_history_clear(harness: HarnessKind, llm_mock: LlmMock) -> None:
    async def body() -> None:
        async with _target(harness, "reply", llm_mock) as url:
            client = await opened_client(url, timeout=_timeout(harness))
            try:
                await client.send_and_collect_terminal("hello", operation_id="op-clear")
                await client.request("history.clear", {"session_id": client.session_id})
                listed = await client.request(
                    "message.list",
                    {"session_id": client.session_id},
                )
                assert listed["messages"] == []
            finally:
                await client.close()

    asyncio.run(body())


@pytest.mark.parametrize("harness", HARNESSES)
def test_dual_contract_server_killed_unknown(harness: HarnessKind, llm_mock: LlmMock) -> None:
    async def body() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "control.sqlite"
            if harness == "dsh":
                llm_mock.enqueue("stall")
            proc, url = spawn_gateway(
                db_path,
                script="stall",
                harness=harness,
                dsh_home=root / "dsh-home" if harness == "dsh" else None,
                workspace=root / "workspace" if harness == "dsh" else None,
                llm_base_url=llm_mock.base_url if harness == "dsh" else None,
                ready_timeout_s=20.0 if harness == "dsh" else 5.0,
            )
            client = await opened_client(url, timeout=_timeout(harness))
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-kill",
                        "text": "hello",
                    },
                )
                if harness == "dsh":
                    llm_mock.wait_for_request(1, timeout_s=15)
                session_id = client.session_id
                port = int(url.rsplit(":", maxsplit=1)[1])
                kill_gateway(proc)
                with suppress(DisconnectedError, RequestTimeoutError):
                    await client.next_event(timeout=0.5)
                if harness == "dsh":
                    llm_mock.release_stall()
                    llm_mock.enqueue("success", text="hello from fake")
                restarted, _restarted_url = spawn_gateway(
                    db_path,
                    port=port,
                    script="reply",
                    harness=harness,
                    dsh_home=root / "dsh-home" if harness == "dsh" else None,
                    workspace=root / "workspace" if harness == "dsh" else None,
                    llm_base_url=llm_mock.base_url if harness == "dsh" else None,
                    ready_timeout_s=20.0 if harness == "dsh" else 5.0,
                )
                try:
                    await client.reconnect()
                    await client.open_session("local-dev-token", session_id=session_id)
                    operation = await client.request(
                        "operation.get",
                        {"session_id": session_id, "operation_id": "op-kill"},
                    )
                    assert operation["status"] == "unknown"
                    listed = await client.request("message.list", {"session_id": session_id})
                    raw_messages = listed["messages"]
                    assert isinstance(raw_messages, list)
                    messages = cast(list[object], raw_messages)
                    user = messages[0]
                    assert isinstance(user, dict)
                    typed_user = cast(dict[str, object], user)
                    assert typed_user["status"] == "delivered"
                    assistant = messages[-1]
                    assert isinstance(assistant, dict)
                    typed_assistant = cast(dict[str, object], assistant)
                    assert typed_assistant["status"] == "unknown"
                    replay = await client.request(
                        "message.send",
                        {
                            "session_id": session_id,
                            "operation_id": "op-kill",
                            "text": "hello",
                        },
                    )
                    assert replay["run_id"] == operation.get("run_id")
                finally:
                    if restarted.poll() is None:
                        restarted.terminate()
                        restarted.wait(timeout=5)
            finally:
                await client.close()
                if proc.poll() is None:
                    kill_gateway(proc)

    asyncio.run(body())
