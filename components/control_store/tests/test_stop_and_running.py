"""T2 mark_running and T3 request_stop."""

from __future__ import annotations

from control_store.api import ControlStore


def test_mark_running_moves_accepted_run(store: ControlStore) -> None:
    accepted = store.accept_send("sess-1", "op-1", "hello")
    run = store.mark_running(accepted.run_id)
    assert run.status == "running"


def test_request_stop_idle_when_no_active_run(store: ControlStore) -> None:
    result = store.request_stop("sess-1")
    assert result.status == "idle"
    assert result.run_id is None
    assert result.stop_requested is False


def test_request_stop_marks_active_run(store: ControlStore) -> None:
    accepted = store.accept_send("sess-1", "op-1", "hello")
    store.mark_running(accepted.run_id)
    result = store.request_stop("sess-1", accepted.run_id)
    assert result.status == "cancelled"
    assert result.run_id == accepted.run_id
    assert result.stop_requested is True
    assert store.get_run(accepted.run_id).stop_requested is True
