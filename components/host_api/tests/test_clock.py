"""current_datetime uses the public Host API clock."""

from __future__ import annotations

from datetime import datetime

from host_api.api import PRODUCTION_TOOLS, HostApi


def test_current_datetime_defaults_to_utc_isoformat() -> None:
    api = HostApi()
    value = api.current_datetime()
    parsed = datetime.fromisoformat(value)
    assert parsed.tzinfo is not None


def test_current_datetime_honors_iana_timezone() -> None:
    api = HostApi()
    value = api.current_datetime("Asia/Shanghai")
    parsed = datetime.fromisoformat(value)
    assert parsed.tzinfo is not None
    offset = parsed.utcoffset()
    assert offset is not None
    assert offset.total_seconds() == 8 * 3600


def test_production_tool_list_is_exactly_current_datetime() -> None:
    api = HostApi()
    assert api.tool_names(test_tools=False) == PRODUCTION_TOOLS
    names = tuple(spec.name for spec in api.list_tools(test_tools=False))
    assert names == PRODUCTION_TOOLS
    assert "current_datetime" in names
    assert "todo_list" in names
    assert "todo_delete" in names


def test_test_tools_extend_the_exact_set() -> None:
    api = HostApi()
    assert api.tool_names(test_tools=True) == PRODUCTION_TOOLS + (
        "needs_approval",
        "slow_tool",
    )
