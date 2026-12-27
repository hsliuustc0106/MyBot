"""Host todo tools write through todo_store and keep delete behind approval."""

from __future__ import annotations

import inspect
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from host_api.api import PRODUCTION_TOOLS, HostApi
from todo_store.api import TodoStore


def test_host_api_requires_explicit_todo_store() -> None:
    params = inspect.signature(HostApi.__init__).parameters
    assert "todo_store" in params
    assert params["todo_store"].default is inspect.Parameter.empty


def test_production_tools_include_todo_set() -> None:
    store = TodoStore(":memory:")
    api = HostApi(store)
    try:
        assert api.tool_names(test_tools=False) == PRODUCTION_TOOLS
        names = tuple(spec.name for spec in api.list_tools(test_tools=False))
        assert names == PRODUCTION_TOOLS
        specs = api.list_tools(test_tools=False)
        delete = next(spec for spec in specs if spec.name == "todo_delete")
        assert delete.requires_approval is True
        for name in ("todo_list", "todo_add", "todo_update", "todo_done"):
            spec = next(item for item in api.list_tools(test_tools=False) if item.name == name)
            assert spec.requires_approval is False
    finally:
        store.close()


def test_todo_tools_add_list_update_done_and_filters(tmp_path: Path) -> None:
    store = TodoStore(tmp_path / "todos.sqlite")
    api = HostApi(store)
    try:
        past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
        created = json.loads(
            api.execute(
                "todo_add",
                {"title": "buy-milk", "notes": "2L", "due_at": past, "priority": "high"},
                test_tools=False,
            )
        )
        todo_id = created["id"]
        assert created["status"] == "open"
        listed = json.loads(api.execute("todo_list", {"overdue": True}, test_tools=False))
        assert listed["items"][0]["id"] == todo_id
        updated = json.loads(
            api.execute(
                "todo_update",
                {"id": todo_id, "title": "buy-oat-milk"},
                test_tools=False,
            )
        )
        assert updated["title"] == "buy-oat-milk"
        done = json.loads(api.execute("todo_done", {"id": todo_id}, test_tools=False))
        assert done["status"] == "done"
        remaining = json.loads(api.execute("todo_list", {"status": "open"}, test_tools=False))
        assert remaining["items"] == []
        try:
            api.execute("todo_add", {"title": "x" * (1024 * 1024)}, test_tools=False)
        except ValueError as exc:
            assert "title exceeds" in str(exc)
        else:
            raise AssertionError("expected 1MB title rejection")
    finally:
        store.close()


def test_todo_delete_execute_removes_only_after_direct_call(tmp_path: Path) -> None:
    store = TodoStore(tmp_path / "todos.sqlite")
    api = HostApi(store)
    try:
        created = json.loads(api.execute("todo_add", {"title": "gone"}, test_tools=False))
        todo_id = created["id"]
        api.validate_call("todo_delete", {"id": todo_id}, test_tools=False)
        assert store.get(todo_id) is not None
        result = json.loads(api.execute("todo_delete", {"id": todo_id}, test_tools=False))
        assert result["deleted"] == [todo_id]
        assert store.get(todo_id) is None
    finally:
        store.close()
