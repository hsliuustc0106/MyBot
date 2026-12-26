"""CHAT-C1 contract case: disconnect during a run and recover with state.sync."""

from __future__ import annotations

import asyncio

from testing.chat_c1.contract_support import contract_target, opened_client


def test_contract_reconnect() -> None:
    async def body() -> None:
        async with contract_target("stall") as (url, _server):
            client = await opened_client(url)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-re",
                        "text": "hello",
                    },
                )
                session_id = client.session_id
                await client.reconnect()
                await client.open_session("local-dev-token", session_id=session_id)
                synced = await client.request("state.sync", {"session_id": session_id})
                assert synced["session_id"] == session_id
                assert synced["state"] in {"idle", "running"}
                assert "active_run" in synced
                assert "last_message_id" in synced
            finally:
                await client.close()

    asyncio.run(body())
