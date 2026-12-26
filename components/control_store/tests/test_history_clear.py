"""T6 crash injection at every phase, then T5 recovery."""

from __future__ import annotations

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
