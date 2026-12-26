"""Approval rows converge on recover and history.clear."""

from __future__ import annotations

from pathlib import Path

from control_store.api import ControlStore, TerminalOutcome


def test_startup_recover_marks_pending_approval_unknown(tmp_path: Path) -> None:
    path = tmp_path / "control.sqlite"
    first = ControlStore(path)
    first.insert_approval("inv-1", "sess-1", "needs_approval", "{}")
    first.close()

    recovered = ControlStore(path)
    try:
        recovered.startup_recover()
        row = recovered.get_approval("inv-1")
        assert row is not None
        assert row.status == "unknown"
        assert recovered.list_pending_approvals("sess-1") == ()
    finally:
        recovered.close()


def test_history_clear_cancels_pending_approval(store: ControlStore) -> None:
    accepted = store.accept_send("sess-1", "op-1", "hello")
    store.mark_running(accepted.run_id)
    store.commit_terminal(accepted.run_id, TerminalOutcome(status="completed", text="world"))
    store.insert_approval("inv-2", "sess-1", "needs_approval", "{}")
    store.history_clear("sess-1", "op-clear")
    row = store.get_approval("inv-2")
    assert row is not None
    assert row.status == "cancelled"
    assert store.list_pending_approvals("sess-1") == ()
