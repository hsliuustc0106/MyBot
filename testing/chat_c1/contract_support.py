"""Helpers for CHAT-C1 contract cases."""

from __future__ import annotations

import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from testing.chat_c1.client import ChatC1Client
from testing.chat_c1.reference_server import ReferenceChatServer


@asynccontextmanager
async def contract_target() -> AsyncGenerator[tuple[str, ReferenceChatServer | None]]:
    override = os.environ.get("CHAT_C1_WS_URL")
    if override:
        yield override, None
        return
    server = ReferenceChatServer()
    url = await server.start()
    try:
        yield url, server
    finally:
        await server.stop()


async def opened_client(url: str) -> ChatC1Client:
    client = ChatC1Client(url, timeout=2.0)
    await client.connect()
    await client.open_session("local-dev-token")
    return client
