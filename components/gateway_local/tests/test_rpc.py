"""CHAT-C1 RPC happy path through the local gateway."""

from __future__ import annotations

import asyncio
from pathlib import Path

from gateway_local.tests.conftest import TOKEN, running_gateway


def test_send_and_list_round_trip(tmp_path: Path) -> None:
    async def body() -> None:
        async with running_gateway(tmp_path, "reply") as (_gateway, client):
            await client.connect()
            await client.open_session(TOKEN)
            _result, deltas, terminal = await client.send_and_collect_terminal(
                "hello",
                operation_id="op-gw-send",
            )
            assert deltas
            params = terminal["params"]
            assert isinstance(params, dict)
            assert params["status"] == "completed"
            listed = await client.request("message.list", {"session_id": client.session_id})
            messages = listed["messages"]
            assert isinstance(messages, list)
            assert messages[0]["role"] == "user"
            assert messages[-1]["status"] == "completed"

    asyncio.run(body())


def test_stop_idle_when_no_active_run(tmp_path: Path) -> None:
    async def body() -> None:
        async with running_gateway(tmp_path, "reply") as (_gateway, client):
            await client.connect()
            await client.open_session(TOKEN)
            stopped = await client.request("reply.stop", {"session_id": client.session_id})
            assert stopped["status"] == "idle"
            assert stopped["run_id"] is None

    asyncio.run(body())
