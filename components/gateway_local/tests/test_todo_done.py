"""Gateway POST /todos/<id>/done covers auth, method, missing store, and path edges."""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import cast

from testing.fakes.harness_fake import FakeHarness

from control_store.api import ControlStore
from gateway_local.api import GatewayLocal
from session_manager.api import SessionManager
from todo_store.api import TodoItem, TodoStatus, TodoStore, TodoStoreError


class BoomTodos:
    def list_todos(
        self,
        *,
        status: TodoStatus | None = None,
        due: bool | None = None,
        overdue: bool | None = None,
        now: datetime | None = None,
    ) -> tuple[TodoItem, ...]:
        del status, due, overdue, now
        return ()

    def list_due(
        self,
        *,
        overdue_only: bool = False,
        now: datetime | None = None,
    ) -> tuple[TodoItem, ...]:
        del overdue_only, now
        return ()

    def mark_done(self, todo_id: str, *, now: datetime | None = None) -> TodoItem:
        del todo_id, now
        raise TodoStoreError("todo complete failed")


def _looks_like_done(raw: bytes) -> bool:
    try:
        loaded = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    if not isinstance(loaded, dict):
        return False
    typed = cast(dict[str, object], loaded)
    return typed.get("status") == "done"


def _fetch(
    url: str,
    *,
    method: str = "GET",
    token: str | None = None,
) -> tuple[int, bytes]:
    headers: dict[str, str] = {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=2) as response:
            return int(response.status), response.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read()


def test_todo_http_done_auth_method_missing_and_paths(tmp_path: Path) -> None:
    async def body() -> None:
        store = ControlStore(tmp_path / "control.sqlite")
        bare_store = ControlStore(tmp_path / "bare.sqlite")
        boom_store = ControlStore(tmp_path / "boom.sqlite")
        todos = TodoStore(tmp_path / "todos.sqlite")
        item = todos.add("finish-me")
        manager = SessionManager(store, FakeHarness("reply"))
        gateway = GatewayLocal(manager, token="local-dev-token", todos=todos)
        bare = GatewayLocal(
            SessionManager(bare_store, FakeHarness("reply")),
            token="local-dev-token",
        )
        boom = GatewayLocal(
            SessionManager(boom_store, FakeHarness("reply")),
            token="local-dev-token",
            todos=BoomTodos(),
        )
        try:
            await gateway.start()
            await bare.start()
            await boom.start()
            done = f"/todos/{item.id}/done"

            missing, missing_raw = await asyncio.to_thread(
                _fetch, f"{gateway.http_url}{done}", method="POST"
            )
            assert missing == 401
            assert json.loads(missing_raw.decode("utf-8"))["error"] == "UNAUTHORIZED"

            wrong, _wrong_raw = await asyncio.to_thread(
                _fetch, f"{gateway.http_url}{done}", method="POST", token="wrong-token"
            )
            assert wrong == 401

            get_status, _get_raw = await asyncio.to_thread(
                _fetch, f"{gateway.http_url}{done}", method="GET", token="local-dev-token"
            )
            assert get_status == 405
            delete_status, _delete_raw = await asyncio.to_thread(
                _fetch, f"{gateway.http_url}{done}", method="DELETE", token="local-dev-token"
            )
            assert delete_status == 405

            unknown, unknown_raw = await asyncio.to_thread(
                _fetch,
                f"{gateway.http_url}/todos/missing-id/done",
                method="POST",
                token="local-dev-token",
            )
            assert unknown == 404
            assert json.loads(unknown_raw.decode("utf-8"))["error"] == "NOT_FOUND"

            no_store, _no_store_raw = await asyncio.to_thread(
                _fetch,
                f"{bare.http_url}{done}",
                method="POST",
                token="local-dev-token",
            )
            assert no_store == 404

            bad, bad_raw = await asyncio.to_thread(
                _fetch,
                f"{boom.http_url}/todos/any-id/done",
                method="POST",
                token="local-dev-token",
            )
            assert bad == 400
            bad_payload = json.loads(bad_raw.decode("utf-8"))
            assert bad_payload["error"] == "INVALID"
            assert bad_payload["message"] == "todo complete failed"

            empty, empty_raw = await asyncio.to_thread(
                _fetch,
                f"{gateway.http_url}/todos//done",
                method="POST",
                token="local-dev-token",
            )
            assert empty in {200, 404}
            assert not _looks_like_done(empty_raw)
            nested, nested_raw = await asyncio.to_thread(
                _fetch,
                f"{gateway.http_url}/todos/a/b/done",
                method="POST",
                token="local-dev-token",
            )
            assert nested in {200, 404}
            assert not _looks_like_done(nested_raw)
            still_open = todos.get(item.id)
            assert still_open is not None
            assert still_open.status == "open"

            ok, ok_raw = await asyncio.to_thread(
                _fetch,
                f"{gateway.http_url}{done}?foo=1",
                method="POST",
                token="local-dev-token",
            )
            assert ok == 200
            payload = json.loads(ok_raw.decode("utf-8"))
            assert payload["id"] == item.id
            assert payload["status"] == "done"
            stored = todos.get(item.id)
            assert stored is not None
            assert stored.status == "done"
        finally:
            await gateway.stop()
            await bare.stop()
            await boom.stop()
            todos.close()
            store.close()
            bare_store.close()
            boom_store.close()

    asyncio.run(body())
