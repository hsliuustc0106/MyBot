"""Harness bindings persist and the last terminal run is readable."""

from __future__ import annotations

from control_store.api import ControlStore, TerminalOutcome


def test_save_and_read_harness_binding(store: ControlStore) -> None:
    store.save_harness_binding("sess-1", "bind-1", durable=True)
    found = store.get_harness_binding("sess-1")
    assert found is not None
    assert found.binding_id == "bind-1"
    assert found.durable is True


def test_last_terminal_run_tracks_cancelled(store: ControlStore) -> None:
    accepted = store.accept_send("sess-1", "op-1", "hello")
    store.mark_running(accepted.run_id)
    store.commit_terminal(accepted.run_id, TerminalOutcome(status="cancelled"))
    last = store.last_terminal_run("sess-1")
    assert last is not None
    assert last.status == "cancelled"
    assert last.id == accepted.run_id


def test_last_terminal_run_ignores_runs_before_history_clear(store: ControlStore) -> None:
    accepted = store.accept_send("sess-1", "op-old", "hello")
    store.mark_running(accepted.run_id)
    store.commit_terminal(accepted.run_id, TerminalOutcome(status="cancelled"))
    store.history_clear("sess-1", "op-clear")
    assert store.last_terminal_run("sess-1") is None
    nxt = store.accept_send("sess-1", "op-new", "again")
    store.mark_running(nxt.run_id)
    store.commit_terminal(nxt.run_id, TerminalOutcome(status="completed", text="ok"))
    last = store.last_terminal_run("sess-1")
    assert last is not None
    assert last.id == nxt.run_id
    assert last.status == "completed"
