"""Per-session turns, cancel notices, and unexpected harness errors."""

from __future__ import annotations

from collections.abc import Iterator

from testing.fakes.harness_fake import FakeHarness

from control_store.api import ControlStore
from harness.api import TurnCompleted, TurnEvent
from session_manager.api import CANCEL_NOTICE
from session_manager.tests.conftest import start_manager


class _BoomHarness(FakeHarness):
    def start_turn(self, session_id: str, run_id: str, text: str) -> Iterator[TurnEvent]:
        del session_id, run_id, text
        raise RuntimeError("boom")
        if False:  # pragma: no cover
            yield TurnCompleted(run_id="x", text="x")


def test_two_sessions_can_run_at_once(store: ControlStore) -> None:
    manager, _harness, _events = start_manager(store, "stall")
    try:
        manager.open_session("sess-2")
        manager.send("sess-1", "op-a", "one")
        manager.send("sess-2", "op-b", "two")
        snap_one = manager.sync_state("sess-1")
        snap_two = manager.sync_state("sess-2")
        assert snap_one.state == "running"
        assert snap_two.state == "running"
        manager.stop("sess-1")
        manager.stop("sess-2")
        assert manager.wait_until_idle()
    finally:
        manager.close()


def test_cancel_notice_is_prepended_on_fake_harness(store: ControlStore) -> None:
    manager, harness, _events = start_manager(store, "stall")
    try:
        manager.send("sess-1", "op-c1", "first")
        manager.stop("sess-1")
        assert manager.wait_until_idle()
        harness.script = "reply"
        manager.send("sess-1", "op-c2", "second")
        assert manager.wait_until_idle()
        assert harness.prompts[-1].startswith(CANCEL_NOTICE)
        assert harness.prompts[-1].endswith("second")
    finally:
        manager.close()


def test_unexpected_exception_commits_unknown(store: ControlStore) -> None:
    harness = _BoomHarness("reply")
    from session_manager.api import SessionManager

    manager = SessionManager(store, harness)
    manager.start()
    try:
        accepted = manager.send("sess-1", "op-boom", "hello")
        assert manager.wait_until_idle()
        run = store.get_run(accepted.run_id)
        assert run.status == "unknown"
        manager.send("sess-1", "op-after", "again")
        assert manager.wait_until_idle()
    finally:
        manager.close()
