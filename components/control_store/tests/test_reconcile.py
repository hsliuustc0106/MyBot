"""Lost commit ack is reconciled by operation_id, never assumed rolled back."""

from __future__ import annotations

from control_store.api import ControlStore, TerminalOutcome


def test_reconcile_returns_committed_send_after_lost_ack(store: ControlStore) -> None:
    accepted = store.accept_send("sess-1", "op-1", "hello")
    found = store.reconcile_operation("op-1")
    assert found is not None
    assert found.run_id == accepted.run_id
    assert found.user_message_id == accepted.user_message_id
    replay = store.accept_send("sess-1", "op-1", "hello")
    assert replay.replayed is True
    assert replay.run_id == accepted.run_id


def test_reconcile_returns_terminal_operation(store: ControlStore) -> None:
    accepted = store.accept_send("sess-1", "op-1", "hello")
    store.mark_running(accepted.run_id)
    committed = store.commit_terminal(
        accepted.run_id,
        TerminalOutcome(status="completed", text="world"),
    )
    found = store.reconcile_operation("op-1")
    assert found is not None
    assert found.status == "completed"
    assert found.assistant_message_id == committed.assistant_message_id


def test_reconcile_missing_operation_is_absent(store: ControlStore) -> None:
    assert store.reconcile_operation("missing") is None
