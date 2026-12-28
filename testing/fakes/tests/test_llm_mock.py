"""Unit tests for the Messages-compatible LLM mock."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from urllib.request import Request, urlopen

import pytest

from testing.fakes.llm_mock import LlmMock


@pytest.fixture
def mock() -> Iterator[LlmMock]:
    server = LlmMock()
    server.start()
    try:
        yield server
    finally:
        server.stop()


def _post(mock: LlmMock, body: dict[str, object]) -> str:
    request = Request(
        f"{mock.base_url}/v1/messages",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=5) as response:
        return response.read().decode("utf-8")


def test_success_records_request_and_streams_text(mock: LlmMock) -> None:
    mock.enqueue("success", text="hello mock")
    payload = _post(mock, {"model": "deepseek-v4-flash", "messages": [{"role": "user"}]})
    assert "hello mock" in payload
    assert mock.requests[0]["model"] == "deepseek-v4-flash"


def test_tool_call_can_emit_multiple_calls(mock: LlmMock) -> None:
    mock.enqueue(
        "tool_call",
        calls=[
            {"id": "call_a", "name": "alpha", "input": {"x": 1}},
            {"id": "call_b", "name": "beta", "input": {"y": 2}},
        ],
    )
    payload = _post(mock, {"tools": []})
    assert payload.count("tool_use") >= 2
    assert "call_a" in payload
    assert "call_b" in payload


def test_slow_success_delays_response(mock: LlmMock) -> None:
    mock.enqueue("slow_success", text="later", delay_s=0.05)
    payload = _post(mock, {"messages": []})
    assert "later" in payload


def test_stall_waits_until_released(mock: LlmMock) -> None:
    mock.enqueue("stall", after_stall="success", text="released")
    result: list[str] = []

    def _call() -> None:
        result.append(_post(mock, {"messages": []}))

    worker = threading.Thread(target=_call)
    worker.start()
    mock.wait_until_stall(timeout_s=5)
    assert result == []
    mock.release_stall()
    worker.join(timeout=5)
    assert result and "released" in result[0]
