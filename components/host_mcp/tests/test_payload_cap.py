from __future__ import annotations

import json
import urllib.request
from typing import cast

from control_store.api import MAX_PAYLOAD_BYTES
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
    with urllib.request.urlopen(request, timeout=5) as response:
        raw = response.read()
        parsed = json.loads(raw.decode("utf-8")) if raw else None
        typed = cast(JsonDict, parsed) if isinstance(parsed, dict) else None
        session_header = response.headers.get("Mcp-Session-Id")
        return int(response.status), typed, session_header


def test_tool_output_is_truncated_with_notice(mcp: HostMcpServer) -> None:
    def _huge(
        name: str,
        arguments: dict[str, object],
        *,
        test_tools: bool,
        cancel_event: object | None = None,
        session_id: str | None = None,
    ) -> str:
        del name, arguments, test_tools, cancel_event, session_id
        return "tool-" + ("x" * (MAX_PAYLOAD_BYTES + 80))

    mcp.api.execute = _huge
    token = mcp.issue_token("sess-1")
    _status, _body, session = _post(
        mcp.url,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {},
            },
        },
        token=token,
    )
    _post(
        mcp.url,
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        token=token,
        session=session,
    )
    status, payload, _ = _post(
        mcp.url,
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "current_datetime", "arguments": {}},
        },
        token=token,
        session=session,
    )
    assert status == 200
    assert payload is not None
    result = payload.get("result")
    assert isinstance(result, dict)
    typed = cast(dict[str, object], result)
    content = typed.get("content")
    assert isinstance(content, list) and content
    first = cast(object, content[0])
    assert isinstance(first, dict)
    text = cast(dict[str, object], first).get("text")
    assert isinstance(text, str)
    assert text.endswith("[truncated]")
    assert len(text.encode("utf-8")) <= MAX_PAYLOAD_BYTES
