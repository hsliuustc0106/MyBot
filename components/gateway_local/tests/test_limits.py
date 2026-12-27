from __future__ import annotations

import asyncio
from pathlib import Path
from urllib.parse import urlparse

from testing.chat_c1.client import ChatC1Client
from testing.chat_c1.errors import RpcError
from websockets.exceptions import InvalidStatus
from websockets.typing import Origin

from control_store.api import MAX_PAYLOAD_BYTES
from gateway_local.api import origin_is_allowed
from gateway_local.tests.conftest import TOKEN, running_gateway


def test_origin_must_match_listen_port() -> None:
    assert origin_is_allowed("http://127.0.0.1:4173", port=4173) is True
    assert origin_is_allowed("http://localhost:4173", port=4173) is True
    assert origin_is_allowed("http://127.0.0.1:5173", port=4173) is False
    assert origin_is_allowed("http://127.0.0.1", port=4173) is False
    assert origin_is_allowed("http://127.0.0.1:0", port=4173) is False


def test_other_loopback_port_origin_is_rejected(tmp_path: Path) -> None:
    async def body() -> None:
        async with running_gateway(tmp_path) as (gateway, _client):
            parsed = urlparse(gateway.url)
            assert parsed.port is not None
            stranger = ChatC1Client(
                gateway.url,
                origin=Origin("http://127.0.0.1:9"),
                timeout=2.0,
            )
            try:
                await stranger.connect()
            except InvalidStatus:
                return
            else:
                raise AssertionError("expected mismatched Origin port to fail")
            finally:
                await stranger.close()

    asyncio.run(body())


def test_matching_listen_port_origin_is_accepted(tmp_path: Path) -> None:
    async def body() -> None:
        async with running_gateway(tmp_path) as (gateway, _client):
            parsed = urlparse(gateway.url)
            assert parsed.port is not None
            browser = ChatC1Client(
                gateway.url,
                origin=Origin(f"http://127.0.0.1:{parsed.port}"),
                timeout=2.0,
            )
            try:
                await browser.connect()
                opened = await browser.open_session(TOKEN)
                assert opened["session_id"] == "sess-1"
            finally:
                await browser.close()

    asyncio.run(body())


def test_oversized_message_send_is_rejected(tmp_path: Path) -> None:
    async def body() -> None:
        async with running_gateway(tmp_path) as (_gateway, client):
            await client.connect()
            await client.open_session(TOKEN)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-too-big",
                        "text": "a" * (MAX_PAYLOAD_BYTES + 1),
                    },
                )
            except RpcError as exc:
                assert exc.code == "INVALID"
            else:
                raise AssertionError("expected oversized send to fail")
            listed = await client.request("message.list", {"session_id": client.session_id})
            messages = listed["messages"]
            assert messages == []

    asyncio.run(body())
