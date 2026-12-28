"""current_datetime uses the public Host API clock."""

from __future__ import annotations

from datetime import datetime

from host_api.api import HostApi
from todo_store.api import TodoStore


def test_current_datetime_defaults_to_utc_isoformat() -> None:
    store = TodoStore(":memory:")
    api = HostApi(store)
    try:
        value = api.current_datetime()
        parsed = datetime.fromisoformat(value)
        assert parsed.tzinfo is not None
    finally:
        store.close()


def test_current_datetime_honors_iana_timezone() -> None:
    store = TodoStore(":memory:")
    api = HostApi(store)
    try:
        value = api.current_datetime("Asia/Shanghai")
        parsed = datetime.fromisoformat(value)
        assert parsed.tzinfo is not None
        offset = parsed.utcoffset()
        assert offset is not None
        assert offset.total_seconds() == 8 * 3600
    finally:
        store.close()


def test_production_tool_list_is_exactly_current_datetime() -> None:
    store = TodoStore(":memory:")
    api = HostApi(store)
    try:
        expected = (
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
        )
        assert api.tool_names(test_tools=False) == expected
        names = tuple(spec.name for spec in api.list_tools(test_tools=False))
        assert names == expected
    finally:
        store.close()


def test_test_tools_extend_the_exact_set() -> None:
    store = TodoStore(":memory:")
    api = HostApi(store)
    try:
        assert api.tool_names(test_tools=True) == (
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
        )
    finally:
        store.close()
