"""Shared Host MCP fixtures."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from control_store.api import ControlStore
from host_api.api import HostApi
from host_mcp.api import HostMcpServer
from todo_store.api import TodoStore


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ControlStore]:
    db = ControlStore(tmp_path / "control.sqlite")
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def mcp(store: ControlStore, tmp_path: Path) -> Iterator[HostMcpServer]:
    todos = TodoStore(tmp_path / "todos.sqlite")
    server = HostMcpServer(store, HostApi(todos, tmp_path), test_tools=True)
    server.start()
    try:
        yield server
    finally:
        server.stop()
        todos.close()
