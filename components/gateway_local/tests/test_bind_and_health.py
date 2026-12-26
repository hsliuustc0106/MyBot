"""Gateway binds loopback only and serves /health."""

from __future__ import annotations

import asyncio
import urllib.request
from pathlib import Path

from testing.fakes.harness_fake import FakeHarness

from control_store.api import ControlStore
from gateway_local.api import GatewayLocal
from session_manager.api import SessionManager


def test_rejects_non_loopback_bind(tmp_path: Path) -> None:
    store = ControlStore(tmp_path / "control.sqlite")
    manager = SessionManager(store, FakeHarness("reply"))
    try:
        try:
            GatewayLocal(manager, token="local-dev-token", host="0.0.0.0")
        except ValueError as exc:
            assert "127.0.0.1" in str(exc)
        else:
            raise AssertionError("expected bind rejection")
    finally:
        store.close()


def test_health_returns_ok_json(tmp_path: Path) -> None:
    async def body() -> None:
        store = ControlStore(tmp_path / "control.sqlite")
        manager = SessionManager(store, FakeHarness("reply"))
        gateway = GatewayLocal(manager, token="local-dev-token")
        try:
            await gateway.start()
            assert gateway.url.startswith("ws://127.0.0.1:")

            def fetch() -> tuple[int, bytes]:
                with urllib.request.urlopen(f"{gateway.http_url}/health", timeout=2) as response:
                    return int(response.status), response.read()

            status, body_bytes = await asyncio.to_thread(fetch)
            assert status == 200
            assert body_bytes == b'{"status":"ok"}'
        finally:
            await gateway.stop()
            store.close()

    asyncio.run(body())
