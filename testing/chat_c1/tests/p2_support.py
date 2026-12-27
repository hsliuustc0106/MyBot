"""Helpers for P2-1 CHAT-C1 reference-server cases."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from testing.chat_c1.client import ChatC1Client
from testing.chat_c1.contract_support import TOKEN
from testing.chat_c1.reference_server import ReferenceChatServer


@asynccontextmanager
async def reference_pair(
    *,
    features: list[str] | None = None,
    timeout: float = 2.0,
) -> AsyncGenerator[tuple[ReferenceChatServer, ChatC1Client]]:
    server = ReferenceChatServer()
    server.chunk_delay = 0.01
    url = await server.start()
    client = ChatC1Client(url, timeout=timeout)
    try:
        await client.connect()
        await client.open_session(TOKEN, features=features or [])
        yield server, client
    finally:
        await client.close()
        await server.stop()
