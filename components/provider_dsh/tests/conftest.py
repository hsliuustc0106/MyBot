"""Shared fixtures for provider_dsh unit and contract tests."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from testing.fakes.llm_mock import LlmMock

from provider_dsh.api import DshHarness
from provider_dsh.setup_dsh import ensure_runtime


@pytest.fixture(scope="session")
def patched_runtime() -> None:
    ensure_runtime()


@pytest.fixture
def llm_mock() -> Iterator[LlmMock]:
    mock = LlmMock()
    mock.start()
    try:
        yield mock
    finally:
        mock.stop()


@pytest.fixture
def harness(tmp_path: Path, llm_mock: LlmMock, patched_runtime: None) -> Iterator[DshHarness]:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    runtime = DshHarness(
        dsh_home=tmp_path / "dsh-home",
        workspace=workspace,
        llm_base_url=llm_mock.base_url,
    )
    runtime.start()
    try:
        yield runtime
    finally:
        runtime.stop()
