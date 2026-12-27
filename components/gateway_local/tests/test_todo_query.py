"""Gateway serves a token-gated read-only todo query without CHAT-C1."""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

from testing.fakes.harness_fake import FakeHarness

from control_store.api import ControlStore
from gateway_local.api import GatewayLocal
from session_manager.api import SessionManager
from todo_store.api import TodoStore


def test_todo_http_query_requires_token_and_filters(tmp_path: Path) -> None:
    async def body() -> None:
        store = ControlStore(tmp_path / "control.sqlite")
        todos = TodoStore(tmp_path / "todos.sqlite")
        past = (datetime.now(UTC) - timedelta(hours=3)).isoformat()
        overdue = todos.add("overdue", due_at=past)
        todos.add("plain")
        manager = SessionManager(store, FakeHarness("reply"))
        gateway = GatewayLocal(manager, token="local-dev-token", todos=todos)
        try:
            await gateway.start()

            def fetch(path: str, token: str | None) -> tuple[int, bytes]:
                headers: dict[str, str] = {}
                if token is not None:
                    headers["Authorization"] = f"Bearer {token}"
                request = urllib.request.Request(f"{gateway.http_url}{path}", headers=headers)
                try:
                    with urllib.request.urlopen(request, timeout=2) as response:
                        return int(response.status), response.read()
                except urllib.error.HTTPError as exc:
                    return int(exc.code), exc.read()

            denied, _ = await asyncio.to_thread(fetch, "/todos", None)
            assert denied == 401
            status, raw = await asyncio.to_thread(fetch, "/todos?status=open", "local-dev-token")
            assert status == 200
            payload = json.loads(raw.decode("utf-8"))
            ids = {item["id"] for item in payload["items"]}
            assert overdue.id in ids
            due_status, due_raw = await asyncio.to_thread(
                fetch, "/todos/due?overdue=1", "local-dev-token"
            )
            assert due_status == 200
            due_payload = json.loads(due_raw.decode("utf-8"))
            assert [item["id"] for item in due_payload["items"]] == [overdue.id]
            query_status, _query_raw = await asyncio.to_thread(
                fetch, "/todos?token=local-dev-token&overdue=true", None
            )
            assert query_status == 401
            overdue_status, overdue_raw = await asyncio.to_thread(
                fetch, "/todos?overdue=true", "local-dev-token"
            )
            assert overdue_status == 200
            overdue_payload = json.loads(overdue_raw.decode("utf-8"))
            assert [item["id"] for item in overdue_payload["items"]] == [overdue.id]
        finally:
            await gateway.stop()
            todos.close()
            store.close()

    asyncio.run(body())
