"""CHAT-C1 contract case: a second send while a reply is running returns BUSY."""

from __future__ import annotations

import asyncio

from testing.chat_c1.contract_support import contract_target, opened_client
from testing.chat_c1.errors import RpcError


def test_contract_busy() -> None:
    async def body() -> None:
        async with contract_target("stall") as (url, _server):
            client = await opened_client(url)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-busy-1",
                        "text": "hello",
                    },
                )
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
            finally:
                await client.close()

    asyncio.run(body())
