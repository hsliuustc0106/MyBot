"""Gateway binds loopback only and serves /health."""

from __future__ import annotations

import asyncio
import urllib.error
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


def test_static_index_is_served_from_static_dir(tmp_path: Path) -> None:
    static_dir = tmp_path / "web-ui"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<!doctype html><title>ui</title>", encoding="utf-8")
    (static_dir / "app.js").write_text("export const ok = true;\n", encoding="utf-8")

    async def body() -> None:
        store = ControlStore(tmp_path / "control.sqlite")
        manager = SessionManager(store, FakeHarness("reply"))
        gateway = GatewayLocal(manager, token="local-dev-token", static_dir=static_dir)
        try:
            await gateway.start()

            def fetch(path: str) -> tuple[int, bytes]:
                with urllib.request.urlopen(f"{gateway.http_url}{path}", timeout=2) as response:
                    return int(response.status), response.read()

            status, body_bytes = await asyncio.to_thread(fetch, "/")
            assert status == 200
            assert b"<title>ui</title>" in body_bytes
            js_status, js_body = await asyncio.to_thread(fetch, "/app.js")
            assert js_status == 200
            assert b"export const ok" in js_body
        finally:
            await gateway.stop()
            store.close()

    asyncio.run(body())


def test_static_path_escape_is_rejected(tmp_path: Path) -> None:
    static_dir = tmp_path / "web-ui"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("ok", encoding="utf-8")
    secret = tmp_path / "secret.txt"
    secret.write_text("nope", encoding="utf-8")

    async def body() -> None:
        store = ControlStore(tmp_path / "control.sqlite")
        manager = SessionManager(store, FakeHarness("reply"))
        gateway = GatewayLocal(manager, token="local-dev-token", static_dir=static_dir)
        try:
            await gateway.start()

            def fetch() -> int:
                try:
                    urllib.request.urlopen(f"{gateway.http_url}/../secret.txt", timeout=2)
                except urllib.error.HTTPError as exc:
                    return int(exc.code)
                return 200

            status = await asyncio.to_thread(fetch)
            assert status == 404
        finally:
            await gateway.stop()
            store.close()

    asyncio.run(body())
