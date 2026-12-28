"""T6 crash injection at every phase, then T5 recovery."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from control_store.api import ControlStore, TerminalOutcome


def _seed_history(store: ControlStore) -> None:
    accepted = store.accept_send("sess-1", "op-1", "hello")
    store.mark_running(accepted.run_id)
    store.commit_terminal(accepted.run_id, TerminalOutcome(status="completed", text="world"))
    assert len(store.list_visible_messages("sess-1")) == 2


@pytest.mark.parametrize("phase", [1, 2, 3])
def test_history_clear_recovers_after_crash(tmp_path: Path, phase: int) -> None:
    path = tmp_path / "control.sqlite"
    crashing = ControlStore(path, crash_after_clear_phase=phase)
    try:
        _seed_history(crashing)
        with pytest.raises(RuntimeError, match=f"phase {phase}"):
            crashing.history_clear("sess-1", "op-clear")
    finally:
        crashing.close()

    recovered = ControlStore(path)
    try:
        report = recovered.startup_recover()
        if phase < 3:
            assert "sess-1" in report.resumed_clears
        visible = recovered.list_visible_messages("sess-1")
        assert visible == ()
        again = recovered.history_clear("sess-1", "op-clear")
        assert again.cleared is True
    finally:
        recovered.close()


def test_history_clear_hides_visible_messages(store: ControlStore) -> None:
    _seed_history(store)
    result = store.history_clear("sess-1", "op-clear")
    assert result.cleared is True
    assert store.list_visible_messages("sess-1") == ()


class _BoomStore(ControlStore):
    def _cancel_pending_approvals_locked(
        self,
        conn: sqlite3.Connection,
        session_id: str | None,
        status: str,
    ) -> tuple[str, ...]:
        super()._cancel_pending_approvals_locked(conn, session_id, status)
        raise RuntimeError("injected crash during history.clear_and_rebind")


def test_history_clear_and_rebind_crash_rolls_back(tmp_path: Path) -> None:
    path = tmp_path / "control.sqlite"
    crashing = _BoomStore(path)
    try:
        _seed_history(crashing)
        crashing.save_harness_binding("sess-1", "bind-old", durable=True)
        crashing.insert_approval("inv-rebind", "sess-1", "needs_approval", "{}")
        with pytest.raises(RuntimeError, match="history.clear_and_rebind"):
            crashing.history_clear_and_rebind("sess-1", "bind-new", "op-rebind")
        assert len(crashing.list_visible_messages("sess-1")) == 2
        binding = crashing.get_harness_binding("sess-1")
        assert binding is not None
        assert binding.binding_id == "bind-old"
        assert len(crashing.list_pending_approvals("sess-1")) == 1
        found = crashing.reconcile_operation("op-rebind")
        assert found is None
    finally:
        crashing.close()


def test_phase1_crash_recovery_completes_original_clear_operation(tmp_path: Path) -> None:
    path = tmp_path / "control.sqlite"
    crashing = ControlStore(path, crash_after_clear_phase=1)
    try:
        _seed_history(crashing)
        with pytest.raises(RuntimeError, match="phase 1"):
            crashing.history_clear("sess-1", "op-clear")
    finally:
        crashing.close()

    recovered = ControlStore(path)
    try:
        recovered.startup_recover()
        found = recovered.reconcile_operation("op-clear")
        assert found is not None
        assert found.status == "completed"
        accepted = recovered.accept_send("sess-1", "op-2", "after-clear")
        recovered.mark_running(accepted.run_id)
        recovered.commit_terminal(
            accepted.run_id,
            TerminalOutcome(status="completed", text="kept"),
        )
        visible_before_retry = recovered.list_visible_messages("sess-1")
        assert [item.text for item in visible_before_retry] == ["after-clear", "kept"]
        retry = recovered.history_clear("sess-1", "op-clear")
        assert retry.cleared is True
        visible_after_retry = recovered.list_visible_messages("sess-1")
        assert [item.text for item in visible_after_retry] == ["after-clear", "kept"]
    finally:
        recovered.close()
