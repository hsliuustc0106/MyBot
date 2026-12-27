"""Host MCP bind, token rejection, and tool list."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from typing import cast

from control_store.api import ControlStore
from host_mcp.api import ApprovalConflict, ApprovalRejected, HostMcpServer

JsonDict = dict[str, object]


def _post(
    url: str,
    payload: dict[str, object],
    *,
    token: str | None,
    session: str | None = None,
) -> tuple[int, JsonDict | None, str | None]:
    body = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if session is not None:
        headers["Mcp-Session-Id"] = session
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            raw = response.read()
            parsed = json.loads(raw.decode("utf-8")) if raw else None
            typed = cast(JsonDict, parsed) if isinstance(parsed, dict) else None
            session_header = response.headers.get("Mcp-Session-Id")
            return int(response.status), typed, session_header
    except urllib.error.HTTPError as exc:
        return int(exc.code), None, None


def test_invalid_token_returns_404_without_creating_invocation(mcp: HostMcpServer) -> None:
    status, _body, _session = _post(
        mcp.url,
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "current_datetime"}},
        token="not-a-real-token",
    )
    assert status == 404
    assert mcp.api.execution_count() == 0


def test_tools_list_matches_test_config(mcp: HostMcpServer) -> None:
    token = mcp.issue_token("sess-1")
    status, _body, session = _post(
        mcp.url,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {}},
        },
        token=token,
    )
    assert status == 200
    assert session
    _post(
        mcp.url,
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        token=token,
        session=session,
    )
    status, listed, _ = _post(
        mcp.url,
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        token=token,
        session=session,
    )
    assert status == 200
    assert listed is not None
    result = listed.get("result")
    assert isinstance(result, dict)
    typed_result = cast(JsonDict, result)
    tools = typed_result.get("tools")
    assert isinstance(tools, list)
    names: list[str] = []
    for item in cast(list[object], tools):
        typed = cast(JsonDict, item) if isinstance(item, dict) else None
        if typed is None:
            continue
        name = typed.get("name")
        if isinstance(name, str):
            names.append(name)
    assert names == [
        "current_datetime",
        "web_search",
        "web_fetch",
        "todo_list",
        "todo_add",
        "todo_update",
        "todo_done",
        "todo_delete",
        "notes_list",
        "notes_search",
        "notes_read",
        "notes_create",
        "notes_update",
        "notes_delete",
        "doc_list",
        "doc_read_pages",
        "needs_approval",
        "slow_tool",
    ]


def test_revoked_token_returns_404_and_legal_retry_runs_once(mcp: HostMcpServer) -> None:
    token = mcp.issue_token("sess-1")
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
    mcp.revoke_session("sess-1")
    status, _body, _session = _post(
        mcp.url,
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {"name": "current_datetime", "arguments": {}},
        },
        token=token,
        session=session,
    )
    assert status == 404
    assert mcp.api.execution_count("current_datetime") == 0
    new_token = mcp.issue_token("sess-1")
    _status, _body, new_session = _post(
        mcp.url,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {}},
        },
        token=new_token,
    )
    status, body, _ = _post(
        mcp.url,
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {"name": "current_datetime", "arguments": {}},
        },
        token=new_token,
        session=new_session,
    )
    assert status == 200
    assert body is not None
    assert mcp.api.execution_count("current_datetime") == 1


def test_invalid_content_length_returns_400(mcp: HostMcpServer) -> None:
    token = mcp.issue_token("sess-1")
    request = urllib.request.Request(
        mcp.url,
        data=b"{}",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Content-Length": "nope",
        },
        method="POST",
    )
    try:
        urllib.request.urlopen(request, timeout=5)
        raise AssertionError("expected HTTP 400")
    except urllib.error.HTTPError as exc:
        assert exc.code == 400


def test_concurrent_resolve_executes_tool_once(mcp: HostMcpServer, store: ControlStore) -> None:
    mcp.issue_token("sess-1")
    store.insert_approval("inv-race", "sess-1", "needs_approval", '{"note":"race"}')
    results: list[object] = []
    errors: list[BaseException] = []

    def _resolve(operation_id: str) -> None:
        try:
            results.append(mcp.resolve_approval("sess-1", "inv-race", "approve", operation_id))
        except BaseException as exc:
            errors.append(exc)

    workers = [
        threading.Thread(target=_resolve, args=("op-a",)),
        threading.Thread(target=_resolve, args=("op-b",)),
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=5)
    assert mcp.api.needs_approval_runs() == 1
    assert len(results) == 1
    assert len(errors) == 1
    assert isinstance(errors[0], (ApprovalConflict, ApprovalRejected))


def test_concurrent_notes_create_emits_matching_receipts(mcp: HostMcpServer) -> None:
    writes: list[object] = []
    lock = threading.Lock()

    def _on_written(write: object) -> None:
        with lock:
            writes.append(write)

    mcp.subscribe_note_written(_on_written)
    token = mcp.issue_token("sess-1")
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
    results: dict[str, JsonDict] = {}
    errors: list[BaseException] = []

    def _create(path: str, content: str, request_id: int) -> None:
        try:
            _status, body, _session = _post(
                mcp.url,
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "method": "tools/call",
                    "params": {
                        "name": "notes_create",
                        "arguments": {"path": path, "content": content},
                    },
                },
                token=token,
                session=session,
            )
            assert body is not None
            results[path] = body
        except BaseException as exc:
            errors.append(exc)

    workers = [
        threading.Thread(target=_create, args=("alpha.md", "alpha-body", 11)),
        threading.Thread(target=_create, args=("beta.md", "beta-body", 12)),
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=5)
    assert errors == []
    payloads: dict[str, dict[str, object]] = {}
    for path, body in results.items():
        result = body.get("result")
        assert isinstance(result, dict)
        typed_result = cast(JsonDict, result)
        content = typed_result.get("content")
        assert isinstance(content, list)
        first = cast(list[object], content)[0]
        assert isinstance(first, dict)
        typed_first = cast(JsonDict, first)
        text = typed_first.get("text")
        assert isinstance(text, str)
        loaded = json.loads(text)
        assert isinstance(loaded, dict)
        payloads[path] = cast(JsonDict, loaded)
    assert payloads["alpha.md"]["path"] == "notes/alpha.md"
    assert payloads["beta.md"]["path"] == "notes/beta.md"
    assert payloads["alpha.md"]["write_id"] != payloads["beta.md"]["write_id"]
    assert len(writes) == 2
    by_path = {}
    for item in writes:
        path = getattr(item, "path", None)
        write_id = getattr(item, "write_id", None)
        sha256 = getattr(item, "sha256", None)
        assert isinstance(path, str)
        by_path[path] = (write_id, sha256)
    assert by_path["notes/alpha.md"] == (
        payloads["alpha.md"]["write_id"],
        payloads["alpha.md"]["sha256"],
    )
    assert by_path["notes/beta.md"] == (
        payloads["beta.md"]["write_id"],
        payloads["beta.md"]["sha256"],
    )
