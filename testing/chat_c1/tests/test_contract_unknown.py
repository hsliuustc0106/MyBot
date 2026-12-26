"""CHAT-C1 contract case: a killed server leaves the operation unknown."""

from __future__ import annotations

import asyncio
import contextlib

from testing.chat_c1.contract_support import contract_target, opened_client
from testing.chat_c1.errors import DisconnectedError, RequestTimeoutError


def test_contract_server_killed_unknown() -> None:
    async def body() -> None:
        async with contract_target() as (url, server):
            client = await opened_client(url)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-kill",
                        "text": "hello",
                    },
                )
                if server is None:
                    raise AssertionError("真实服务器路径需要外部注入 kill，S1 使用内置参考服务器")
                session_id = client.session_id
                await server.kill()
                with contextlib.suppress(DisconnectedError, RequestTimeoutError):
                    await client.next_event(timeout=0.5)
                await client.reconnect()
                await client.open_session("local-dev-token", session_id=session_id)
                operation = await client.request(
                    "operation.get",
                    {"session_id": session_id, "operation_id": "op-kill"},
                )
                assert operation["status"] == "unknown"
            finally:
                await client.close()

    asyncio.run(body())
