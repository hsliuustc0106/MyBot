"""BUSY when a session already has a non-terminal run."""

from __future__ import annotations

import pytest

from control_store.api import ControlStore, ControlStoreBusy, TerminalOutcome


def test_second_send_is_busy_while_run_active(store: ControlStore) -> None:
    store.accept_send("sess-1", "op-1", "hello")
    with pytest.raises(ControlStoreBusy) as exc:
        store.accept_send("sess-1", "op-2", "again")
    assert exc.value.code == "BUSY"


def test_history_clear_is_busy_while_run_active(store: ControlStore) -> None:
    store.accept_send("sess-1", "op-1", "hello")
    with pytest.raises(ControlStoreBusy) as exc:
        store.history_clear("sess-1", "op-clear")
    assert exc.value.code == "BUSY"


def test_send_after_terminal_is_accepted(store: ControlStore) -> None:
    first = store.accept_send("sess-1", "op-1", "hello")
    store.mark_running(first.run_id)
    store.commit_terminal(first.run_id, TerminalOutcome(status="completed", text="ok"))
    second = store.accept_send("sess-1", "op-2", "again")
    assert second.replayed is False
