"""Shared helpers for gateway_local tests."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from testing.chat_c1.client import ChatC1Client
from testing.fakes.harness_fake import FakeHarness, ScriptName

from control_store.api import ControlStore
from gateway_local.api import GatewayLocal
from session_manager.api import SessionManager

TOKEN = "local-dev-token"


@asynccontextmanager
async def running_gateway(
    tmp_path: Path,
    script: ScriptName = "reply",
) -> AsyncGenerator[tuple[GatewayLocal, ChatC1Client]]:
    store = ControlStore(tmp_path / "control.sqlite")
    manager = SessionManager(store, FakeHarness(script, reply_text="hello from fake"))
    gateway = GatewayLocal(manager, token=TOKEN)
    url = await gateway.start()
    client = ChatC1Client(url, timeout=2.0)
    try:
        yield gateway, client
    finally:
        await client.close()
        await gateway.stop()
        store.close()
