"""Host MCP bind, token rejection, and tool list."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import cast

from host_mcp.api import HostMcpServer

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
    assert names == ["current_datetime", "needs_approval", "slow_tool"]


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
