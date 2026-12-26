"""SIGKILL between end_turn and commit, and DSH SIGKILL mid-turn, both yield unknown."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import tempfile
from pathlib import Path
from typing import cast

import pytest

from testing.chat_c1.contract_support import (
    TOKEN,
    kill_gateway,
    opened_client,
    spawn_gateway,
    wait_for_path,
)
from testing.chat_c1.errors import DisconnectedError, RequestTimeoutError
from testing.fakes.llm_mock import LlmMock

pytestmark = pytest.mark.usefixtures("patched_dsh_runtime")


def test_server_killed_between_end_turn_and_commit_is_unknown(llm_mock: LlmMock) -> None:
    async def body() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "control.sqlite"
            hold = root / "hold-before-commit"
            llm_mock.enqueue("success", text="durable-reply")
            proc, url = spawn_gateway(
                db_path,
                harness="dsh",
                script="reply",
                dsh_home=root / "dsh-home",
                workspace=root / "workspace",
                llm_base_url=llm_mock.base_url,
                module="testing.chat_c1.s4_server",
                extra_args=["--hold-before-commit", str(hold)],
                ready_timeout_s=20.0,
            )
            client = await opened_client(url, timeout=15.0)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-hold",
                        "text": "hello",
                    },
                )
                session_id = client.session_id
                wait_for_path(hold, timeout_s=20.0)
                port = int(url.rsplit(":", maxsplit=1)[1])
                kill_gateway(proc)
                with contextlib.suppress(DisconnectedError, RequestTimeoutError):
                    await client.next_event(timeout=0.5)
                llm_mock.enqueue("success", text="should-not-replay")
                restarted, _url = spawn_gateway(
                    db_path,
                    port=port,
                    harness="dsh",
                    script="reply",
                    dsh_home=root / "dsh-home",
                    workspace=root / "workspace",
                    llm_base_url=llm_mock.base_url,
                    ready_timeout_s=20.0,
                )
                try:
                    await client.reconnect()
                    await client.open_session(TOKEN, session_id=session_id)
                    operation = await client.request(
                        "operation.get",
                        {"session_id": session_id, "operation_id": "op-hold"},
                    )
                    assert operation["status"] == "unknown"
                    listed = await client.request("message.list", {"session_id": session_id})
                    raw_messages = listed["messages"]
                    assert isinstance(raw_messages, list)
                    messages = cast(list[object], raw_messages)
                    assistant = messages[-1]
                    assert isinstance(assistant, dict)
                    typed_assistant = cast(dict[str, object], assistant)
                    assert typed_assistant["status"] == "unknown"
                    assert "text" not in typed_assistant
                    replay = await client.request(
                        "message.send",
                        {
                            "session_id": session_id,
                            "operation_id": "op-hold",
                            "text": "hello",
                        },
                    )
                    assert replay["run_id"] == operation.get("run_id")
                    listed_again = await client.request(
                        "message.list",
                        {"session_id": session_id},
                    )
                    raw_again = listed_again["messages"]
                    assert isinstance(raw_again, list)
                    again = cast(list[object], raw_again)
                    assert len(again) == len(messages)
                    for item in again:
                        if isinstance(item, dict):
                            typed_item = cast(dict[str, object], item)
                            assert typed_item.get("text") != "durable-reply"
                finally:
                    if restarted.poll() is None:
                        restarted.terminate()
                        restarted.wait(timeout=5)
            finally:
                await client.close()
                if proc.poll() is None:
                    kill_gateway(proc)

    asyncio.run(body())


def test_dsh_killed_mid_turn_is_unknown_and_not_replayed(llm_mock: LlmMock) -> None:
    async def body() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "control.sqlite"
            pid_file = root / "dsh.pid"
            llm_mock.enqueue("stall")
            proc, url = spawn_gateway(
                db_path,
                harness="dsh",
                script="stall",
                dsh_home=root / "dsh-home",
                workspace=root / "workspace",
                llm_base_url=llm_mock.base_url,
                module="testing.chat_c1.s4_server",
                extra_args=["--pid-file", str(pid_file)],
                ready_timeout_s=20.0,
            )
            client = await opened_client(url, timeout=15.0)
            try:
                sent = await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-dsh-kill",
                        "text": "hello",
                    },
                )
                llm_mock.wait_for_request(1, timeout_s=15)
                wait_for_path(pid_file, timeout_s=5.0)
                os.kill(int(pid_file.read_text(encoding="utf-8")), signal.SIGKILL)
                terminal = None
                for _ in range(20):
                    event = await client.next_event(timeout=15.0)
                    if event.get("event") == "reply.terminal":
                        terminal = event
                        break
                assert terminal is not None
                params = terminal["params"]
                assert isinstance(params, dict)
                assert params["status"] == "unknown"
                operation = await client.request(
                    "operation.get",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-dsh-kill",
                    },
                )
                assert operation["status"] == "unknown"
                replay = await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-dsh-kill",
                        "text": "hello",
                    },
                )
                assert replay["run_id"] == sent["run_id"]
                listed = await client.request(
                    "message.list",
                    {"session_id": client.session_id},
                )
                raw_messages = listed["messages"]
                assert isinstance(raw_messages, list)
                messages = cast(list[object], raw_messages)
                assert len(messages) == 2
            finally:
                llm_mock.release_stall()
                await client.close()
                if proc.poll() is None:
                    kill_gateway(proc)

    asyncio.run(body())
