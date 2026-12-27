"""Shared fixtures for todo L2 tests."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from testing.fakes.llm_mock import LlmMock

from provider_dsh.api import ensure_runtime


@pytest.fixture(scope="session")
def patched_dsh_runtime() -> None:
    ensure_runtime()


@pytest.fixture
def llm_mock() -> Iterator[LlmMock]:
    mock = LlmMock()
    mock.start()
    try:
        yield mock
    finally:
        mock.stop()
