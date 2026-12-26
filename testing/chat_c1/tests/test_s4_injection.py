"""Cancel and crash-recovery notices are injected into the next DSH prompt."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

import pytest

from session_manager.api import CANCEL_NOTICE, RECOVERY_NOTICE
from testing.chat_c1.contract_support import (
    TOKEN,
    contract_target,
    kill_gateway,
    opened_client,
    spawn_gateway,
)
from testing.fakes.llm_mock import LlmMock

pytestmark = pytest.mark.usefixtures("patched_dsh_runtime")


def _request_blob(mock: LlmMock) -> str:
    assert mock.requests
    return str(mock.requests[-1])


def test_cancel_notice_is_injected_into_next_prompt(llm_mock: LlmMock) -> None:
    async def body() -> None:
        async with contract_target("stall", harness="dsh", llm_mock=llm_mock) as (url, _gw):
            client = await opened_client(url, timeout=15.0)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-cancel-1",
                        "text": "please wait",
                    },
                )
                llm_mock.wait_for_request(1, timeout_s=15)
                await client.request("reply.stop", {"session_id": client.session_id})
                cancelled = None
                for _ in range(12):
                    event = await client.next_event(timeout=15.0)
                    if event.get("event") == "reply.terminal":
                        cancelled = event
                        break
                assert cancelled is not None
                llm_mock.release_stall()
                llm_mock.enqueue("success", text="after-cancel")
                _result, _deltas, terminal = await client.send_and_collect_terminal(
                    "continue",
                    operation_id="op-cancel-2",
                )
                params = terminal["params"]
                assert isinstance(params, dict)
                assert params["status"] == "completed"
                blob = _request_blob(llm_mock)
                assert CANCEL_NOTICE in blob
                assert "continue" in blob
            finally:
                await client.close()

    asyncio.run(body())


def test_recovery_notice_is_injected_after_unknown_run(llm_mock: LlmMock) -> None:
    async def body() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "control.sqlite"
            dsh_home = root / "dsh-home"
            workspace = root / "workspace"
            llm_mock.enqueue("stall")
            proc, url = spawn_gateway(
                db_path,
                harness="dsh",
                script="stall",
                dsh_home=dsh_home,
                workspace=workspace,
                llm_base_url=llm_mock.base_url,
                ready_timeout_s=20.0,
            )
            client = await opened_client(url, timeout=15.0)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-recover-1",
                        "text": "first",
                    },
                )
                llm_mock.wait_for_request(1, timeout_s=15)
                session_id = client.session_id
                port = int(url.rsplit(":", maxsplit=1)[1])
                kill_gateway(proc)
                llm_mock.release_stall()
                llm_mock.enqueue("success", text="after-recover")
                restarted, restarted_url = spawn_gateway(
                    db_path,
                    port=port,
                    harness="dsh",
                    script="reply",
                    dsh_home=dsh_home,
                    workspace=workspace,
                    llm_base_url=llm_mock.base_url,
                    ready_timeout_s=20.0,
                )
                try:
                    await client.reconnect()
                    await client.open_session(TOKEN, session_id=session_id)
                    operation = await client.request(
                        "operation.get",
                        {"session_id": session_id, "operation_id": "op-recover-1"},
                    )
                    assert operation["status"] == "unknown"
                    _result, _deltas, terminal = await client.send_and_collect_terminal(
                        "second",
                        operation_id="op-recover-2",
                    )
                    params = terminal["params"]
                    assert isinstance(params, dict)
                    assert params["status"] == "completed"
                    blob = _request_blob(llm_mock)
                    assert RECOVERY_NOTICE in blob
                    assert "second" in blob
                    replay = await client.request(
                        "message.send",
                        {
                            "session_id": session_id,
                            "operation_id": "op-recover-1",
                            "text": "first",
                        },
                    )
                    assert replay["run_id"] == operation.get("run_id")
                finally:
                    if restarted.poll() is None:
                        restarted.terminate()
                        restarted.wait(timeout=5)
                    del restarted_url
            finally:
                await client.close()
                if proc.poll() is None:
                    kill_gateway(proc)

    asyncio.run(body())
