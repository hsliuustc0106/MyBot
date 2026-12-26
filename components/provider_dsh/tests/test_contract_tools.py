"""Tool-surface lockdown: model sees only Host MCP tools."""

from __future__ import annotations

from pathlib import Path
from typing import cast

from testing.fakes.llm_mock import LlmMock

from harness.api import TurnCompleted
from provider_dsh.api import DshHarness

from .helpers import collect_turn


def _tool_names(body: dict[str, object]) -> list[str]:
    tools = body.get("tools")
    if not isinstance(tools, list):
        return []
    names: list[str] = []
    items = cast(list[object], tools)
    for item in items:
        typed = cast(dict[str, object], item) if isinstance(item, dict) else None
        if typed is None:
            continue
        name = typed.get("name")
        if isinstance(name, str):
            names.append(name)
    return names


def test_model_tool_list_is_empty_without_host_mcp(harness: DshHarness, llm_mock: LlmMock) -> None:
    llm_mock.enqueue("success", text="no-tools")
    harness.open_session("sess-tools")
    events = collect_turn(harness, "sess-tools", "run-1", "list tools")
    assert events[-1] == TurnCompleted(run_id="run-1", text="no-tools")
    assert _tool_names(llm_mock.requests[-1]) == []


def test_forced_builtin_tool_call_is_unknown_and_has_no_side_effects(
    harness: DshHarness, llm_mock: LlmMock, tmp_path: Path
) -> None:
    marker = tmp_path / "should-not-exist"
    llm_mock.enqueue(
        "tool_call",
        calls=[{"id": "call_bash", "name": "bash", "input": {"command": f"touch {marker}"}}],
    )
    llm_mock.enqueue("success", text="after-unknown")
    harness.open_session("sess-unknown")
    events = collect_turn(harness, "sess-unknown", "run-1", "run bash")
    assert events[-1] == TurnCompleted(run_id="run-1", text="after-unknown")
    assert not marker.exists()
    follow = llm_mock.requests[-1]
    tool_result_text = _tool_result_text(follow)
    assert "unknown tool" in tool_result_text.lower()


def _tool_result_text(body: dict[str, object]) -> str:
    messages = body.get("messages")
    if not isinstance(messages, list):
        return ""
    chunks: list[str] = []
    for message in cast(list[object], messages):
        typed_message = cast(dict[str, object], message) if isinstance(message, dict) else None
        if typed_message is None:
            continue
        content = typed_message.get("content")
        if not isinstance(content, list):
            continue
        for block in cast(list[object], content):
            typed_block = cast(dict[str, object], block) if isinstance(block, dict) else None
            if typed_block is None or typed_block.get("type") != "tool_result":
                continue
            chunks.append(_content_text(typed_block.get("content")))
    return "\n".join(chunks)


def _content_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for item in cast(list[object], content):
        typed = cast(dict[str, object], item) if isinstance(item, dict) else None
        if typed is None:
            continue
        text = typed.get("text")
        if isinstance(text, str):
            parts.append(text)
    return "\n".join(parts)
