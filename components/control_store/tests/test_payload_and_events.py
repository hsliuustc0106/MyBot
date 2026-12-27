from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from control_store.api import (
    EVENT_RETENTION_DAYS,
    MAX_PAYLOAD_BYTES,
    ControlStore,
    ControlStoreError,
    TerminalOutcome,
    truncate_payload,
)


def test_oversized_send_is_rejected(store: ControlStore) -> None:
    text = "a" * (MAX_PAYLOAD_BYTES + 1)
    with pytest.raises(ControlStoreError) as raised:
        store.accept_send("sess-1", "op-big", text)
    assert raised.value.code == "INVALID"
    assert store.list_visible_messages("sess-1") == ()


def test_truncate_payload_keeps_utf8_and_notice() -> None:
    text = "汉" * 20000
    clipped = truncate_payload(text)
    encoded = clipped.encode("utf-8")
    assert len(encoded) <= MAX_PAYLOAD_BYTES
    assert clipped.endswith("[truncated]")
    clipped.encode("utf-8").decode("utf-8")


def test_startup_recover_prunes_expired_events_but_keeps_latest_clear(
    tmp_path: Path,
) -> None:
    path = tmp_path / "control.sqlite"
    store = ControlStore(path)
    accepted = store.accept_send("sess-1", "op-1", "hello")
    store.mark_running(accepted.run_id)
    store.commit_terminal(accepted.run_id, TerminalOutcome(status="completed", text="world"))
    store.history_clear("sess-1", "op-clear")
    store.close()

    old = (datetime.now(UTC) - timedelta(days=EVENT_RETENTION_DAYS + 1)).isoformat()
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "UPDATE events SET created_at = ? WHERE kind != 'history.clear.phase3'",
            (old,),
        )
        conn.execute(
            """
            INSERT INTO events (session_id, run_id, kind, payload, created_at)
            VALUES ('sess-1', NULL, 'run.terminal', '{}', ?)
            """,
            (old,),
        )
        conn.commit()
        before = int(conn.execute("SELECT COUNT(*) FROM events").fetchone()[0])
    finally:
        conn.close()
    assert before >= 2

    recovered = ControlStore(path)
    try:
        recovered.startup_recover()
        assert recovered.last_terminal_run("sess-1") is None
    finally:
        recovered.close()

    conn = sqlite3.connect(path)
    try:
        kinds = [
            str(row[0]) for row in conn.execute("SELECT kind FROM events ORDER BY id").fetchall()
        ]
        stale = int(
            conn.execute(
                "SELECT COUNT(*) FROM events WHERE kind = 'run.terminal' AND created_at = ?",
                (old,),
            ).fetchone()[0]
        )
    finally:
        conn.close()
    assert "history.clear.phase3" in kinds
    assert "run.terminal" not in kinds
    assert stale == 0
