"""Startup recovery marks an interrupted run unknown and does not replay."""

from __future__ import annotations

from pathlib import Path

from testing.fakes.harness_fake import FakeHarness

from control_store.api import ControlStore
from session_manager.api import SessionManager


def test_startup_recover_marks_inflight_run_unknown(tmp_path: Path) -> None:
    path = tmp_path / "control.sqlite"
    first_store = ControlStore(path)
    accepted = first_store.accept_send("sess-1", "op-kill", "hello")
    first_store.mark_running(accepted.run_id)
    first_store.close()

    recovered_store = ControlStore(path)
    recovered = SessionManager(recovered_store, FakeHarness("reply"))
    try:
        report = recovered.start()
        assert accepted.run_id in report.unknown_run_ids
        run = recovered_store.get_run(accepted.run_id)
        assert run.status == "unknown"
        messages = recovered.list_messages("sess-1")
        user = [item for item in messages if item.role == "user"][0]
        assistant = [item for item in messages if item.role == "assistant"][0]
        assert user.status == "delivered"
        assert user.text == "hello"
        assert assistant.status == "unknown"
        assert assistant.text is None
        replay = recovered.send("sess-1", "op-kill", "hello")
        assert replay.replayed is True
        assert recovered.wait_until_idle()
        assert recovered_store.get_run(accepted.run_id).status == "unknown"
        assert recovered_store.assistant_message_count(accepted.run_id) == 1
    finally:
        recovered.close()
        recovered_store.close()
