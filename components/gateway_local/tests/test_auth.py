"""Token and Origin checks reject unauthorized clients."""

from __future__ import annotations

import asyncio
from pathlib import Path

from testing.chat_c1.client import ChatC1Client
from testing.chat_c1.errors import RpcError
from websockets.exceptions import InvalidStatus
from websockets.typing import Origin

from gateway_local.tests.conftest import TOKEN, running_gateway


def test_wrong_token_returns_unauthorized(tmp_path: Path) -> None:
    async def body() -> None:
        async with running_gateway(tmp_path) as (_gateway, client):
            await client.connect()
            try:
                await client.open_session("wrong-token")
            except RpcError as exc:
                assert exc.code == "UNAUTHORIZED"
            else:
                raise AssertionError("expected UNAUTHORIZED")

    asyncio.run(body())


def test_missing_origin_is_rejected(tmp_path: Path) -> None:
    async def body() -> None:
        async with running_gateway(tmp_path) as (gateway, _client):
            bare = ChatC1Client(gateway.url, origin=None, timeout=2.0)
            try:
                await bare.connect()
            except InvalidStatus:
                return
            else:
                raise AssertionError("expected missing Origin to fail")
            finally:
                await bare.close()

    asyncio.run(body())


def test_disallowed_origin_is_rejected(tmp_path: Path) -> None:
    async def body() -> None:
        async with running_gateway(tmp_path) as (gateway, _client):
            stranger = ChatC1Client(gateway.url, origin=Origin("http://evil.example"), timeout=2.0)
            try:
                await stranger.connect()
            except InvalidStatus:
                return
            else:
                raise AssertionError("expected disallowed Origin to fail")
            finally:
                await stranger.close()

    asyncio.run(body())


def test_loopback_origin_with_port_is_accepted(tmp_path: Path) -> None:
    async def body() -> None:
        async with running_gateway(tmp_path) as (gateway, _client):
            browser = ChatC1Client(
                gateway.url,
                origin=Origin("http://127.0.0.1:4173"),
                timeout=2.0,
            )
            try:
                await browser.connect()
                opened = await browser.open_session(TOKEN)
                assert opened["session_id"] == "sess-1"
            finally:
                await browser.close()

            local = ChatC1Client(
                gateway.url,
                origin=Origin("http://localhost:5173"),
                timeout=2.0,
            )
            try:
                await local.connect()
                opened = await local.open_session(TOKEN)
                assert opened["protocol"] == "CHAT-C1/v0"
            finally:
                await local.close()

    asyncio.run(body())


def test_non_loopback_origin_with_port_is_rejected(tmp_path: Path) -> None:
    async def body() -> None:
        async with running_gateway(tmp_path) as (gateway, _client):
            stranger = ChatC1Client(
                gateway.url,
                origin=Origin("http://evil.example:4173"),
                timeout=2.0,
            )
            try:
                await stranger.connect()
            except InvalidStatus:
                return
            else:
                raise AssertionError("expected non-loopback Origin to fail")
            finally:
                await stranger.close()

    asyncio.run(body())


def test_valid_token_opens_session(tmp_path: Path) -> None:
    async def body() -> None:
        async with running_gateway(tmp_path) as (_gateway, client):
            await client.connect()
            opened = await client.open_session(TOKEN)
            assert opened["session_id"] == "sess-1"
            assert opened["protocol"] == "CHAT-C1/v0"

    asyncio.run(body())
