"""CHAT-C1 contract case: history.clear removes visible messages."""

from __future__ import annotations

import asyncio

from testing.chat_c1.contract_support import contract_target, opened_client


def test_contract_history_clear() -> None:
    async def body() -> None:
        async with contract_target("reply") as (url, _server):
            client = await opened_client(url)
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
