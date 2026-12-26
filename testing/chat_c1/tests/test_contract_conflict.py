"""CHAT-C1 contract case: same operation_id with different text returns CONFLICT."""

from __future__ import annotations

import asyncio

from testing.chat_c1.contract_support import contract_target, opened_client
from testing.chat_c1.errors import RpcError


def test_contract_conflict() -> None:
    async def body() -> None:
        async with contract_target("reply") as (url, _server):
            client = await opened_client(url)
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
