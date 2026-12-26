"""SQLite CHECK constraints reject illegal assistant message shapes."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from control_store.api import ControlStore, TerminalOutcome


def test_cancelled_assistant_with_text_is_rejected(store: ControlStore, tmp_path: Path) -> None:
    accepted = store.accept_send("sess-1", "op-1", "hello")
    store.mark_running(accepted.run_id)
    store.request_stop("sess-1", accepted.run_id)
    store.commit_terminal(
        accepted.run_id,
        TerminalOutcome(status="completed", text="partial", draft_text="partial"),
    )
    messages = store.list_visible_messages("sess-1")
    assistant = [item for item in messages if item.role == "assistant"][0]
    assert assistant.status == "cancelled"
    assert assistant.text is None

    conn = sqlite3.connect(tmp_path / "control.sqlite")
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO messages (
                    id, session_id, run_id, role, status, text, visible, created_at
                ) VALUES ('bad', 'sess-1', ?, 'assistant', 'cancelled', 'nope', 1, 'now')
                """,
                (accepted.run_id,),
            )
            conn.commit()
    finally:
        conn.close()


def test_failed_terminal_keeps_error_and_drops_text(store: ControlStore) -> None:
    accepted = store.accept_send("sess-1", "op-fail", "hello")
    store.mark_running(accepted.run_id)
    store.commit_terminal(
        accepted.run_id,
        TerminalOutcome(
            status="failed",
            text="secret draft",
            error_code="UNAVAILABLE",
            error_message="harness failed",
            draft_text="secret draft",
        ),
    )
    assistant = [
        item for item in store.list_visible_messages("sess-1") if item.role == "assistant"
    ][0]
    assert assistant.status == "failed"
    assert assistant.text is None
    assert assistant.error_code == "UNAVAILABLE"
    assert assistant.error_message == "harness failed"
