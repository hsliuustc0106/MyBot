from __future__ import annotations

import json
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest

from control_store.api import ControlStore
from host_api.api import ENV_API_KEY, ENV_BASE_URL, HostApi
from host_mcp.api import HostMcpServer, ToolProgress
from testing.fakes.keenable_mock import KeenableMock
from todo_store.api import TodoStore

JsonDict = dict[str, object]


def _secret() -> str:
    return "keen" + "_mcp_" + "fixture" + "value77"


def _scan_sqlite(path: Path, secret: str) -> None:
    needle = secret.encode("utf-8")
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(path) + suffix)
        if candidate.is_file():
            assert needle not in candidate.read_bytes()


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
    with urllib.request.urlopen(request, timeout=5) as response:
        raw = response.read()
        parsed = json.loads(raw.decode("utf-8")) if raw else None
        typed = cast(JsonDict, parsed) if isinstance(parsed, dict) else None
        session_header = response.headers.get("Mcp-Session-Id")
        return int(response.status), typed, session_header


def _open(mcp: HostMcpServer) -> tuple[str, str]:
    token = mcp.issue_token("sess-web")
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


def _tool_text(payload: JsonDict | None) -> str:
    assert payload is not None
    result = payload.get("result")
    assert isinstance(result, dict)
    content = cast(JsonDict, result).get("content")
    assert isinstance(content, list) and content
    first = cast(list[object], content)[0]
    assert isinstance(first, dict)
    text = cast(JsonDict, first).get("text")
    assert isinstance(text, str)
    return text


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ControlStore]:
    db = ControlStore(tmp_path / "control.sqlite")
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def keenable_mock(monkeypatch: pytest.MonkeyPatch) -> Iterator[KeenableMock]:
    mock = KeenableMock()
    mock.start()
    monkeypatch.delenv(ENV_API_KEY, raising=False)
    monkeypatch.setenv(ENV_BASE_URL, mock.base_url)
    try:
        yield mock
    finally:
        mock.stop()


@pytest.fixture
def web_mcp(
    store: ControlStore, keenable_mock: KeenableMock, tmp_path: Path
) -> Iterator[HostMcpServer]:
    del keenable_mock
    todos = TodoStore(tmp_path / "todos.sqlite")
    server = HostMcpServer(store, HostApi(todos), test_tools=False)
    server.start()
    try:
        yield server
    finally:
        server.stop()
        todos.close()


def test_mcp_web_search_and_fetch(web_mcp: HostMcpServer, keenable_mock: KeenableMock) -> None:
    keenable_mock.enqueue("success")
    keenable_mock.enqueue("success", content="page body")
    token, session = _open(web_mcp)
    status, listed, _ = _post(
        web_mcp.url,
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        token=token,
        session=session,
    )
    assert status == 200
    assert listed is not None
    result = listed.get("result")
    assert isinstance(result, dict)
    tools = cast(JsonDict, result).get("tools")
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
    ]
    _status, search_body, _ = _post(
        web_mcp.url,
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "web_search", "arguments": {"query": "mcp search"}},
        },
        token=token,
        session=session,
    )
    search_loaded: object = json.loads(_tool_text(search_body))
    assert isinstance(search_loaded, dict)
    search = cast(JsonDict, search_loaded)
    assert search["ok"] is True
    _status, fetch_body, _ = _post(
        web_mcp.url,
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "web_fetch", "arguments": {"url": "https://1.1.1.1/page"}},
        },
        token=token,
        session=session,
    )
    fetched_loaded: object = json.loads(_tool_text(fetch_body))
    assert isinstance(fetched_loaded, dict)
    fetched = cast(JsonDict, fetched_loaded)
    assert fetched["content"] == "page body"


def test_mcp_rejects_loopback_fetch_before_upstream(
    web_mcp: HostMcpServer, keenable_mock: KeenableMock
) -> None:
    token, session = _open(web_mcp)
    _status, body, _ = _post(
        web_mcp.url,
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "web_fetch", "arguments": {"url": "http://127.0.0.1/x"}},
        },
        token=token,
        session=session,
    )
    loaded: object = json.loads(_tool_text(body))
    assert isinstance(loaded, dict)
    payload = cast(JsonDict, loaded)
    assert payload["error"] == "rejected_url"
    assert keenable_mock.request_count() == 0


def test_progress_hook_records_web_search(
    web_mcp: HostMcpServer, keenable_mock: KeenableMock
) -> None:
    keenable_mock.enqueue("success")
    seen: list[ToolProgress] = []
    web_mcp.subscribe_progress(seen.append)
    token, session = _open(web_mcp)
    _post(
        web_mcp.url,
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "web_search", "arguments": {"query": "progress"}},
        },
        token=token,
        session=session,
    )
    statuses = [item.status for item in seen if item.tool == "web_search"]
    assert statuses[0] == "running"
    assert statuses[-1] == "completed"


def test_progress_listener_error_does_not_fail_tool_call(
    web_mcp: HostMcpServer, keenable_mock: KeenableMock
) -> None:
    keenable_mock.enqueue("success")

    def _boom(event: ToolProgress) -> None:
        del event
        raise RuntimeError("listener failed")

    web_mcp.subscribe_progress(_boom)
    token, session = _open(web_mcp)
    status, body, _ = _post(
        web_mcp.url,
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "web_search", "arguments": {"query": "progress"}},
        },
        token=token,
        session=session,
    )
    assert status == 200
    loaded: object = json.loads(_tool_text(body))
    assert isinstance(loaded, dict)
    payload = cast(JsonDict, loaded)
    assert payload["ok"] is True


def test_api_key_absent_from_sqlite_and_tool_result(
    web_mcp: HostMcpServer,
    keenable_mock: KeenableMock,
    store: ControlStore,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    secret = _secret()
    monkeypatch.setenv(ENV_API_KEY, secret)
    keenable_mock.enqueue("success")
    token, session = _open(web_mcp)
    _status, body, _ = _post(
        web_mcp.url,
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "web_search", "arguments": {"query": "secret scan"}},
        },
        token=token,
        session=session,
    )
    text = _tool_text(body)
    assert secret not in text
    sqlite_path = tmp_path / "control.sqlite"
    assert sqlite_path.is_file()
    _scan_sqlite(sqlite_path, secret)
    headers = keenable_mock.requests[0]["headers"]
    assert isinstance(headers, dict)
    typed_headers = cast(dict[str, object], headers)
    assert typed_headers.get("x-api-key") == secret
    del store
