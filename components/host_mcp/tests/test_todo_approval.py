"""todo_delete stays pending until approval and has no deny side effect."""

from __future__ import annotations

import json
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest

from control_store.api import ControlStore
from host_api.api import HostApi
from host_mcp.api import HostMcpServer
from todo_store.api import TodoStore

JsonDict = dict[str, object]


def _post(
    url: str,
    payload: dict[str, object],
    *,
    token: str,
    session: str | None = None,
) -> tuple[int, JsonDict | None, str | None]:
    body = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
    }
    if session is not None:
        headers["Mcp-Session-Id"] = session
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=5) as response:
        raw = response.read()
        parsed = json.loads(raw.decode("utf-8")) if raw else None
        typed = cast(JsonDict, parsed) if isinstance(parsed, dict) else None
        session_header = response.headers.get("Mcp-Session-Id")
        return int(response.status), typed, session_header


def _open(mcp: HostMcpServer, session_id: str) -> tuple[str, str]:
    token = mcp.issue_token(session_id)
    _status, _body, session = _post(
        mcp.url,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {}},
        },
        token=token,
    )
    assert session
    _post(
        mcp.url,
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        token=token,
        session=session,
    )
    return token, session


def _call(
    mcp: HostMcpServer,
    token: str,
    session: str,
    name: str,
    arguments: dict[str, object],
    request_id: int,
) -> JsonDict:
    status, body, _ = _post(
        mcp.url,
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
        token=token,
        session=session,
    )
    assert status == 200
    assert body is not None
    result = body.get("result")
    assert isinstance(result, dict)
    return cast(JsonDict, result)


@pytest.fixture
def todo_pair(tmp_path: Path) -> Iterator[tuple[HostMcpServer, TodoStore, ControlStore]]:
    store = ControlStore(tmp_path / "control.sqlite")
    todos = TodoStore(tmp_path / "todos.sqlite")
    mcp = HostMcpServer(store, HostApi(todos), test_tools=False)
    mcp.start()
    try:
        yield mcp, todos, store
    finally:
        mcp.stop()
        todos.close()
        store.close()


def _result_text(result: JsonDict) -> str:
    content = result.get("content")
    assert isinstance(content, list)
    first = cast(JsonDict, content[0])
    text = first.get("text")
    assert isinstance(text, str)
    return text


def test_todo_add_list_done_passthrough(
    todo_pair: tuple[HostMcpServer, TodoStore, ControlStore],
) -> None:
    mcp, todos, _store = todo_pair
    token, session = _open(mcp, "sess-todo")
    added = _call(mcp, token, session, "todo_add", {"title": "write-report"}, 2)
    created = json.loads(_result_text(added))
    todo_id = created["id"]
    listed = json.loads(_result_text(_call(mcp, token, session, "todo_list", {}, 3)))
    assert listed["items"][0]["id"] == todo_id
    updated = json.loads(
        _result_text(
            _call(
                mcp,
                token,
                session,
                "todo_update",
                {"id": todo_id, "title": "write-report-v2", "notes": "edited"},
                4,
            )
        )
    )
    assert updated["title"] == "write-report-v2"
    assert updated["notes"] == "edited"
    done = json.loads(_result_text(_call(mcp, token, session, "todo_done", {"id": todo_id}, 5)))
    assert done["status"] == "done"
    loaded = todos.get(todo_id)
    assert loaded is not None
    assert loaded.status == "done"


def test_todo_delete_deny_leaves_row(
    todo_pair: tuple[HostMcpServer, TodoStore, ControlStore],
) -> None:
    mcp, todos, _store = todo_pair
    token, session = _open(mcp, "sess-deny")
    created = json.loads(
        _result_text(_call(mcp, token, session, "todo_add", {"title": "keep-me"}, 2))
    )
    todo_id = created["id"]
    pending = _call(mcp, token, session, "todo_delete", {"id": todo_id}, 3)
    payload = json.loads(_result_text(pending))
    assert payload["status"] == "pending_approval"
    invocation_id = payload["invocation_id"]
    assert isinstance(invocation_id, str)
    assert todos.get(todo_id) is not None
    resolved = mcp.resolve_approval("sess-deny", invocation_id, "deny", "op-deny")
    assert resolved["status"] == "denied"
    assert todos.get(todo_id) is not None


def test_todo_delete_approve_removes_row(
    todo_pair: tuple[HostMcpServer, TodoStore, ControlStore],
) -> None:
    mcp, todos, _store = todo_pair
    token, session = _open(mcp, "sess-approve")
    first = json.loads(_result_text(_call(mcp, token, session, "todo_add", {"title": "a"}, 2)))
    second = json.loads(_result_text(_call(mcp, token, session, "todo_add", {"title": "b"}, 3)))
    pending = _call(
        mcp,
        token,
        session,
        "todo_delete",
        {"ids": [first["id"], second["id"]]},
        4,
    )
    payload = json.loads(_result_text(pending))
    invocation_id = payload["invocation_id"]
    assert isinstance(invocation_id, str)
    assert todos.get(str(first["id"])) is not None
    resolved = mcp.resolve_approval("sess-approve", invocation_id, "approve", "op-approve")
    assert resolved["status"] == "completed"
    assert todos.get(str(first["id"])) is None
    assert todos.get(str(second["id"])) is None


def test_todo_delete_approve_missing_id_marks_failed_and_replays(
    todo_pair: tuple[HostMcpServer, TodoStore, ControlStore],
) -> None:
    mcp, todos, store = todo_pair
    token, session = _open(mcp, "sess-mixed")
    first = json.loads(_result_text(_call(mcp, token, session, "todo_add", {"title": "a"}, 2)))
    second = json.loads(_result_text(_call(mcp, token, session, "todo_add", {"title": "b"}, 3)))
    pending = _call(
        mcp,
        token,
        session,
        "todo_delete",
        {"ids": [first["id"], "missing-id", second["id"]]},
        4,
    )
    payload = json.loads(_result_text(pending))
    invocation_id = payload["invocation_id"]
    assert isinstance(invocation_id, str)
    before = Path(todos.path).read_bytes()
    first_result = mcp.resolve_approval("sess-mixed", invocation_id, "approve", "op-mixed")
    assert first_result["status"] == "failed"
    result_text = first_result.get("result_text")
    assert isinstance(result_text, str)
    assert "todo not found: missing-id" in result_text
    row = store.get_approval(invocation_id)
    assert row is not None
    assert row.status == "failed"
    assert row.result_text == result_text
    assert row.resolve_result is not None
    replay = mcp.resolve_approval("sess-mixed", invocation_id, "approve", "op-mixed")
    assert replay == first_result
    assert todos.get(str(first["id"])) is not None
    assert todos.get(str(second["id"])) is not None
    assert Path(todos.path).read_bytes() == before


def test_failed_approval_hides_absolute_paths_on_store_and_replay(
    todo_pair: tuple[HostMcpServer, TodoStore, ControlStore],
) -> None:
    mcp, _todos, store = todo_pair
    cases = (
        ("inv-posix", "/home/tester/secret"),
        ("inv-windows", "C:\\Users\\tester\\secret"),
    )
    for invocation_id, raw_path in cases:
        store.insert_approval(invocation_id, "sess-path", "todo_delete", '{"id":"gone"}')

        def _boom(
            name: str,
            arguments: dict[str, object],
            *,
            test_tools: bool,
            cancel_event: object = None,
            session_id: str | None = None,
            path: str = raw_path,
        ) -> str:
            del name, arguments, test_tools, cancel_event, session_id
            raise RuntimeError(f"failed to read {path}")

        original = mcp.api.execute
        mcp.api.execute = _boom
        try:
            first = mcp.resolve_approval(
                "sess-path", invocation_id, "approve", f"op-{invocation_id}"
            )
        finally:
            mcp.api.execute = original
        assert first["status"] == "failed"
        assert first["result_text"] == "internal error"
        replay = mcp.resolve_approval("sess-path", invocation_id, "approve", f"op-{invocation_id}")
        assert replay == first
        row = store.get_approval(invocation_id)
        assert row is not None
        assert row.status == "failed"
        assert row.result_text == "internal error"
        stored = json.dumps(
            {
                "result_text": first.get("result_text"),
                "replay": replay.get("result_text"),
                "row": row.result_text,
                "resolve_result": row.resolve_result,
            }
        )
        assert raw_path not in stored
        assert "/home/tester/secret" not in stored
        assert "C:\\Users\\tester\\secret" not in stored
        assert "tester" not in stored
