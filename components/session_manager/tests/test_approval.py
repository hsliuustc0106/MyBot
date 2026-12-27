"""Approval resolve replay, conflict, and single execution."""

from __future__ import annotations

import json
import threading
from pathlib import Path

from testing.fakes.harness_fake import FakeHarness

from control_store.api import ControlStore, ControlStoreConflict
from host_api.api import open_host_api
from host_mcp.api import HostMcpServer
from session_manager.api import SessionManager


def _manager(tmp_path: Path) -> tuple[SessionManager, HostMcpServer, ControlStore]:
    store = ControlStore(tmp_path / "control.sqlite")
    mcp = HostMcpServer(store, open_host_api(tmp_path / "todos.sqlite"), test_tools=True)
    mcp.start()
    manager = SessionManager(store, FakeHarness("reply"), host_mcp=mcp)
    manager.start()
    return manager, mcp, store


def test_approval_resolve_replay_keeps_run_id_and_conflict(tmp_path: Path) -> None:
    manager, mcp, store = _manager(tmp_path)
    try:
        store.insert_approval("inv-1", "sess-1", "needs_approval", '{"note":"z"}')
        resolved = manager.resolve_approval("sess-1", "inv-1", "approve", "op-1")
        assert manager.wait_until_idle()
        replay = manager.resolve_approval("sess-1", "inv-1", "approve", "op-1")
        assert replay["run_id"] == resolved["run_id"]
        assert mcp.api.needs_approval_runs() == 1
        try:
            manager.resolve_approval("sess-1", "inv-1", "deny", "op-1")
        except ControlStoreConflict as exc:
            assert exc.code == "CONFLICT"
        else:
            raise AssertionError("expected CONFLICT")
        try:
            manager.resolve_approval("sess-1", "inv-other", "approve", "op-1")
        except ControlStoreConflict as exc:
            assert exc.code == "CONFLICT"
        else:
            raise AssertionError("expected CONFLICT")
    finally:
        manager.close()
        mcp.stop()
        mcp.api.todos.close()
        store.close()


def test_concurrent_approval_resolve_executes_once(tmp_path: Path) -> None:
    manager, mcp, store = _manager(tmp_path)
    try:
        store.insert_approval("inv-2", "sess-1", "needs_approval", '{"note":"c"}')
        outcomes: list[object] = []

        def _resolve(operation_id: str) -> None:
            try:
                outcomes.append(
                    manager.resolve_approval("sess-1", "inv-2", "approve", operation_id)
                )
            except Exception as exc:
                outcomes.append(exc)

        workers = [
            threading.Thread(target=_resolve, args=("op-a",)),
            threading.Thread(target=_resolve, args=("op-b",)),
        ]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=5)
        assert mcp.api.needs_approval_runs() == 1
        success_count = sum(1 for item in outcomes if isinstance(item, dict))
        failure_count = sum(1 for item in outcomes if isinstance(item, Exception))
        assert success_count == 1
        assert failure_count == 1
    finally:
        manager.close()
        mcp.stop()
        mcp.api.todos.close()
        store.close()


def test_failed_approval_resolve_replays_the_same_result(tmp_path: Path) -> None:
    manager, mcp, store = _manager(tmp_path)
    try:
        first = json.loads(mcp.api.execute("todo_add", {"title": "keep-a"}, test_tools=True))
        second = json.loads(mcp.api.execute("todo_add", {"title": "keep-b"}, test_tools=True))
        store.insert_approval(
            "inv-mixed",
            "sess-1",
            "todo_delete",
            json.dumps(
                {"ids": [first["id"], "missing-id", second["id"]]},
                sort_keys=True,
            ),
        )
        resolved = manager.resolve_approval("sess-1", "inv-mixed", "approve", "op-mixed")
        assert resolved["status"] == "failed"
        result_text = resolved.get("result_text")
        assert isinstance(result_text, str)
        assert "todo not found: missing-id" in result_text
        replay = manager.resolve_approval("sess-1", "inv-mixed", "approve", "op-mixed")
        assert replay == resolved
        row = store.get_approval("inv-mixed")
        assert row is not None
        assert row.status == "failed"
        assert mcp.api.todos.get(str(first["id"])) is not None
        assert mcp.api.todos.get(str(second["id"])) is not None
    finally:
        manager.close()
        mcp.stop()
        mcp.api.todos.close()
        store.close()
