"""CHAT-C1 contract case: resend the same operation_id and payload."""

from __future__ import annotations

import asyncio

from testing.chat_c1.contract_support import contract_target, opened_client


def test_contract_idempotent_resend() -> None:
    async def body() -> None:
        async with contract_target("reply") as (url, _server):
            client = await opened_client(url)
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
