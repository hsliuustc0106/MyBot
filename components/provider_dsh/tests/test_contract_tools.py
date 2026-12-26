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
    blob = str(follow).lower()
    assert "unknown tool" in blob or "bash" in blob
