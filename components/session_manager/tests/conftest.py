"""Shared fixtures for session manager tests."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from testing.fakes.harness_fake import FakeHarness, ScriptName

from control_store.api import ControlStore
from session_manager.api import SessionEvent, SessionManager


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ControlStore]:
    db = ControlStore(tmp_path / "control.sqlite")
    try:
        yield db
    finally:
        db.close()


def start_manager(
    store: ControlStore,
    script: ScriptName = "reply",
    *,
    reply_text: str = "hello from fake",
) -> tuple[SessionManager, FakeHarness, list[SessionEvent]]:
    harness = FakeHarness(script, reply_text=reply_text)
    manager = SessionManager(store, harness)
    events: list[SessionEvent] = []
    manager.subscribe(events.append)
    manager.start()
    return manager, harness, events
