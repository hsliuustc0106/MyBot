"""Shared fixtures for control_store tests."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from control_store.api import ControlStore


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ControlStore]:
    db = ControlStore(tmp_path / "control.sqlite")
    try:
        yield db
    finally:
        db.close()
