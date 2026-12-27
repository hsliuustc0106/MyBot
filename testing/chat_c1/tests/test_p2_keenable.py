from __future__ import annotations

import asyncio
import json
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest

from provider_dsh.api import build_child_env
from runtime.api import RuntimeConfig, assemble
from testing.chat_c1.client import ChatC1Client
from testing.chat_c1.contract_support import TOKEN, opened_client
from testing.fakes.keenable_mock import KeenableMock
from testing.fakes.llm_mock import LlmMock

pytestmark = pytest.mark.usefixtures("patched_dsh_runtime")

SEARCH_TOOL = "mcp__host__web_search"
FETCH_TOOL = "mcp__host__web_fetch"


def _secret() -> str:
    return "keen" + "_dsh_" + "fixture" + "value55"


def _as_dict(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    typed = cast(dict[object, object], value)
    result: dict[str, object] = {}
    for key, item in typed.items():
        if isinstance(key, str):
            result[key] = item
    return result


def _tool_result_text(body: dict[str, object]) -> str:
    messages = body.get("messages")
    if not isinstance(messages, list):
        return ""
    chunks: list[str] = []
    for message in cast(list[object], messages):
        typed_message = _as_dict(message)
        if typed_message is None:
            continue
        content = typed_message.get("content")
        if not isinstance(content, list):
            continue
        for block in cast(list[object], content):
            typed_block = _as_dict(block)
            if typed_block is None or typed_block.get("type") != "tool_result":
                continue
            raw = typed_block.get("content")
            if isinstance(raw, str):
                chunks.append(raw)
            elif isinstance(raw, list):
                for part in cast(list[object], raw):
                    typed_part = _as_dict(part)
                    if typed_part is None:
                        continue
                    text = typed_part.get("text")
                    if isinstance(text, str):
                        chunks.append(text)
    return "\n".join(chunks)


async def _wait_terminal(client: ChatC1Client, timeout: float = 20.0) -> dict[str, object]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        event = await client.next_event(timeout=max(0.1, deadline - time.monotonic()))
        if event.get("event") == "reply.terminal":
            params = event.get("params")
            typed = _as_dict(params)
            return {} if typed is None else typed
    raise TimeoutError("reply.terminal")


def _scan_tree(root: Path, secret: str) -> None:
    needle = secret.encode("utf-8")
    if not root.exists():
        return
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        assert needle not in path.read_bytes()


def _scan_sqlite(path: Path, secret: str) -> None:
    needle = secret.encode("utf-8")
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(path) + suffix)
        if candidate.is_file():
            assert needle not in candidate.read_bytes()


@pytest.fixture
def keenable_mock(monkeypatch: pytest.MonkeyPatch) -> Iterator[KeenableMock]:
    mock = KeenableMock()
    mock.start()
    monkeypatch.setenv("MYBOT_KEENABLE_BASE_URL", mock.base_url)
    monkeypatch.delenv("KEENABLE_API_KEY", raising=False)
    monkeypatch.delenv("MYBOT_KEENABLE_TIMEOUT_S", raising=False)
    try:
        yield mock
    finally:
        mock.stop()


def test_dsh_web_search_and_fetch_use_offline_mock(
    llm_mock: LlmMock, keenable_mock: KeenableMock
) -> None:
    async def body() -> None:
        keenable_mock.enqueue("success")
        keenable_mock.enqueue("success", content="dsh fetch body")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assembled = assemble(
                RuntimeConfig(
                    db_path=root / "control.sqlite",
                    token=TOKEN,
                    harness="dsh",
                    dsh_home=root / "dsh-home",
                    workspace=root / "workspace",
                    llm_base_url=llm_mock.base_url,
                )
            )
            url = await assembled.start()
            llm_mock.enqueue(
                "tool_call",
                calls=[{"id": "call_search", "name": SEARCH_TOOL, "input": {"query": "offline"}}],
            )
            llm_mock.enqueue(
                "tool_call",
                calls=[
                    {
                        "id": "call_fetch",
                        "name": FETCH_TOOL,
                        "input": {"url": "https://1.1.1.1/page"},
                    }
                ],
            )
            llm_mock.enqueue("success", text="web-ack")
            client = await opened_client(url, timeout=20.0)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-web",
                        "text": "search then fetch",
                    },
                )
                terminal = await _wait_terminal(client)
                message = _as_dict(terminal.get("message"))
                assert message is not None
                assert message.get("status") == "completed"
                texts = [_tool_result_text(item) for item in llm_mock.requests]
                joined = "\n".join(texts)
                assert "Mock hit" in joined
                assert "dsh fetch body" in joined
                assert assembled.host_mcp is not None
                assert assembled.host_mcp.api.execution_count("web_search") == 1
                assert assembled.host_mcp.api.execution_count("web_fetch") == 1
            finally:
                await client.close()
                await assembled.stop()

    asyncio.run(body())


def test_dsh_maps_rate_limit_timeout_and_rejects_loopback(
    llm_mock: LlmMock,
    keenable_mock: KeenableMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def body() -> None:
        keenable_mock.enqueue("rate_limited", retry_after_seconds=4)
        keenable_mock.enqueue("timeout", delay_s=1.2)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assembled = assemble(
                RuntimeConfig(
                    db_path=root / "control.sqlite",
                    token=TOKEN,
                    harness="dsh",
                    dsh_home=root / "dsh-home",
                    workspace=root / "workspace",
                    llm_base_url=llm_mock.base_url,
                )
            )
            url = await assembled.start()
            llm_mock.enqueue(
                "tool_call",
                calls=[{"id": "call_limit", "name": SEARCH_TOOL, "input": {"query": "limited"}}],
            )
            llm_mock.enqueue("success", text="after-limit")
            client = await opened_client(url, timeout=20.0)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-limit",
                        "text": "search limited",
                    },
                )
                terminal = await _wait_terminal(client)
                message = _as_dict(terminal.get("message"))
                assert message is not None
                assert message.get("status") == "completed"
                follow = llm_mock.requests[-1]
                limited = _tool_result_text(follow)
                assert "rate_limited" in limited
            finally:
                await client.close()
                await assembled.stop()

        monkeypatch.setenv("MYBOT_KEENABLE_TIMEOUT_S", "0.2")
        llm_mock.requests.clear()
        llm_mock.clear_scripts()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assembled = assemble(
                RuntimeConfig(
                    db_path=root / "control.sqlite",
                    token=TOKEN,
                    harness="dsh",
                    dsh_home=root / "dsh-home",
                    workspace=root / "workspace",
                    llm_base_url=llm_mock.base_url,
                )
            )
            url = await assembled.start()
            llm_mock.enqueue(
                "tool_call",
                calls=[{"id": "call_slow", "name": SEARCH_TOOL, "input": {"query": "slow"}}],
            )
            llm_mock.enqueue("success", text="after-timeout")
            client = await opened_client(url, timeout=20.0)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-timeout",
                        "text": "search slow",
                    },
                )
                terminal = await _wait_terminal(client)
                message = _as_dict(terminal.get("message"))
                assert message is not None
                assert message.get("status") == "completed"
                timed = _tool_result_text(llm_mock.requests[-1])
                assert "timeout" in timed
            finally:
                await client.close()
                await assembled.stop()

        llm_mock.requests.clear()
        llm_mock.clear_scripts()
        before = keenable_mock.request_count()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assembled = assemble(
                RuntimeConfig(
                    db_path=root / "control.sqlite",
                    token=TOKEN,
                    harness="dsh",
                    dsh_home=root / "dsh-home",
                    workspace=root / "workspace",
                    llm_base_url=llm_mock.base_url,
                )
            )
            url = await assembled.start()
            llm_mock.enqueue(
                "tool_call",
                calls=[
                    {
                        "id": "call_loop",
                        "name": FETCH_TOOL,
                        "input": {"url": "http://127.0.0.1/private"},
                    }
                ],
            )
            llm_mock.enqueue("success", text="after-reject")
            client = await opened_client(url, timeout=20.0)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-loop",
                        "text": "fetch loopback",
                    },
                )
                terminal = await _wait_terminal(client)
                message = _as_dict(terminal.get("message"))
                assert message is not None
                assert message.get("status") == "completed"
                rejected = _tool_result_text(llm_mock.requests[-1])
                assert "rejected_url" in rejected
                assert keenable_mock.request_count() == before
            finally:
                await client.close()
                await assembled.stop()

    asyncio.run(body())


def test_dsh_key_does_not_leak_to_home_sqlite_or_logs(
    llm_mock: LlmMock,
    keenable_mock: KeenableMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = _secret()
    monkeypatch.setenv("KEENABLE_API_KEY", secret)

    async def body() -> None:
        keenable_mock.enqueue("success")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assembled = assemble(
                RuntimeConfig(
                    db_path=root / "control.sqlite",
                    token=TOKEN,
                    harness="dsh",
                    dsh_home=root / "dsh-home",
                    workspace=root / "workspace",
                    llm_base_url=llm_mock.base_url,
                )
            )
            url = await assembled.start()
            llm_mock.enqueue(
                "tool_call",
                calls=[{"id": "call_key", "name": SEARCH_TOOL, "input": {"query": "keyed"}}],
            )
            llm_mock.enqueue("success", text="after-key")
            client = await opened_client(url, timeout=20.0)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-key",
                        "text": "search keyed",
                    },
                )
                terminal = await _wait_terminal(client)
                message = _as_dict(terminal.get("message"))
                assert message is not None
                assert message.get("status") == "completed"
                follow = json.dumps(llm_mock.requests[-1])
                assert secret not in follow
            finally:
                await client.close()
                await assembled.stop()
            _scan_tree(root / "dsh-home", secret)
            _scan_tree(root / "workspace", secret)
            sqlite_path = root / "control.sqlite"
            _scan_sqlite(sqlite_path, secret)
            for log_path in root.rglob("*.log"):
                assert secret.encode("utf-8") not in log_path.read_bytes()
            headers = keenable_mock.requests[0]["headers"]
            assert isinstance(headers, dict)
            typed_headers = cast(dict[str, object], headers)
            assert typed_headers.get("x-api-key") == secret
            assert keenable_mock.requests[0]["path"] == "/v1/search"
            child_env = build_child_env(
                dsh_home=root / "dsh-home",
                llm_base_url=llm_mock.base_url,
                api_key="dummy-dsh-key",
                node=root / "node",
                source={
                    "PATH": "/usr/bin",
                    "HOME": str(root),
                    "LANG": "C.UTF-8",
                    "LC_ALL": "C.UTF-8",
                    "KEENABLE_API_KEY": secret,
                },
            )
            assert "KEENABLE_API_KEY" not in child_env
            assert secret not in child_env.values()

    asyncio.run(body())
