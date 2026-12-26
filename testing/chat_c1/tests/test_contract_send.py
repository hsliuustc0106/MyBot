"""CHAT-C1 contract case: send a user message and observe a completed reply."""

from __future__ import annotations

import asyncio

from testing.chat_c1.contract_support import contract_target, opened_client


def test_contract_send() -> None:
    async def body() -> None:
        async with contract_target("reply") as (url, _server):
            client = await opened_client(url)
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
