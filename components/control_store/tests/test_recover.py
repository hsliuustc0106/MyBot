"""T5 marks non-terminal runs unknown and keeps the user message delivered."""

from __future__ import annotations

from pathlib import Path

from control_store.api import ControlStore


def test_startup_recover_marks_active_run_unknown(tmp_path: Path) -> None:
    path = tmp_path / "control.sqlite"
    first = ControlStore(path)
    accepted = first.accept_send("sess-1", "op-1", "hello")
    first.mark_running(accepted.run_id)
    first.close()

    recovered = ControlStore(path)
    try:
        report = recovered.startup_recover()
        assert accepted.run_id in report.unknown_run_ids
        run = recovered.get_run(accepted.run_id)
        assert run.status == "unknown"
        messages = recovered.list_visible_messages("sess-1")
        user = [item for item in messages if item.role == "user"][0]
        assistant = [item for item in messages if item.role == "assistant"][0]
        assert user.status == "delivered"
        assert user.text == "hello"
        assert assistant.status == "unknown"
        assert assistant.text is None
        replay = recovered.accept_send("sess-1", "op-1", "hello")
        assert replay.replayed is True
        assert replay.run_id == accepted.run_id
    finally:
        recovered.close()


def test_startup_recover_lists_stop_requested_run_as_cancelled(tmp_path: Path) -> None:
    path = tmp_path / "control.sqlite"
    first = ControlStore(path)
    accepted = first.accept_send("sess-1", "op-stop", "hello")
    first.mark_running(accepted.run_id)
    first.request_stop("sess-1", accepted.run_id)
    first.close()

    recovered = ControlStore(path)
    try:
        report = recovered.startup_recover()
        assert accepted.run_id not in report.unknown_run_ids
        run = recovered.get_run(accepted.run_id)
        assert run.status == "cancelled"
        assistant = [
            item for item in recovered.list_visible_messages("sess-1") if item.role == "assistant"
        ][0]
        assert assistant.status == "cancelled"
        assert assistant.text is None
    finally:
        recovered.close()
