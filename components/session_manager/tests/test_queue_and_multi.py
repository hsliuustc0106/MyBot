"""Cross-session runs, queue drain, interrupt, and pending approval status."""

from __future__ import annotations

import time
from pathlib import Path

from testing.fakes.harness_fake import FakeHarness

from control_store.api import AcceptQueueResult, AcceptSendResult, ControlStore
from host_api.api import HostApi
from host_mcp.api import ApprovalRequest, HostMcpServer
from session_manager.api import SessionEvent, SessionManager
from session_manager.tests.conftest import start_manager


def test_stop_one_session_leaves_the_other_running(store: ControlStore) -> None:
    manager, _harness, _events = start_manager(store, "stall")
    try:
        manager.open_session("sess-2")
        manager.send("sess-1", "op-a", "one")
        manager.send("sess-2", "op-b", "two")
        manager.stop("sess-1")
        assert manager.wait_until_idle(session_id="sess-1")
        snap_two = manager.sync_state("sess-2")
        assert snap_two.state == "running"
        listed_one = manager.list_messages("sess-1")
        assistant = [item for item in listed_one if item.role == "assistant"]
        assert assistant
        assert assistant[0].status == "cancelled"
        assert assistant[0].text is None
        manager.stop("sess-2")
        assert manager.wait_until_idle()
    finally:
        manager.close()


def test_queue_auto_starts_after_final(store: ControlStore) -> None:
    manager, harness, events = start_manager(store, "stall")
    try:
        manager.send("sess-1", "op-run", "first")
        queued = manager.submit("sess-1", "op-queued", "second", mode="queue")
        assert isinstance(queued, AcceptQueueResult)
        assert queued.queue_id
        listed = manager.list_queue("sess-1")
        assert listed[0]["text"] == "second"
        manager.edit_queue_item("sess-1", str(listed[0]["queue_id"]), "second-edited", "op-edit")
        harness.script = "reply"
        manager.stop("sess-1")
        assert manager.wait_until_idle()
        manager.wait_until_idle(timeout=3.0)
        deadline_ok = False
        for _ in range(50):
            texts = [item.text for item in manager.list_messages("sess-1") if item.text]
            if "second-edited" in texts:
                deadline_ok = True
                break
            manager.wait_until_idle(timeout=0.1)
        if not deadline_ok:
            manager.wait_until_idle(timeout=2.0)
        texts = [item.text for item in manager.list_messages("sess-1") if item.role == "user"]
        assert "second-edited" in texts
        assert any(event.event == "queue.updated" for event in events)
    finally:
        manager.close()


def test_interrupt_leaves_no_partial_assistant_text(store: ControlStore) -> None:
    manager, harness, _events = start_manager(store, "stall")
    try:
        manager.send("sess-1", "op-slow", "slow")
        deadline = time.monotonic() + 2.0
        while manager.sync_state("sess-1").state != "running" and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.05)
        harness.script = "reply"
        interrupted = manager.submit("sess-1", "op-fast", "fast", mode="interrupt")
        assert isinstance(interrupted, AcceptSendResult)
        assert interrupted.run_id == "run-op-fast"
        assert manager.wait_until_idle()
        assistants = [item for item in manager.list_messages("sess-1") if item.role == "assistant"]
        assert assistants[0].status == "cancelled"
        assert assistants[0].text is None
        assert assistants[-1].status == "completed"
        assert assistants[-1].text == "hello from fake"
    finally:
        manager.close()


def test_pending_approval_sets_session_status(tmp_path: Path) -> None:
    store = ControlStore(tmp_path / "control.sqlite")
    mcp = HostMcpServer(store, HostApi(), test_tools=True)
    mcp.start()
    manager = SessionManager(store, FakeHarness("reply"), host_mcp=mcp)
    events: list[SessionEvent] = []
    manager.subscribe(events.append)
    manager.start()
    try:
        store.insert_approval("inv-status", "sess-1", "needs_approval", '{"note":"z"}')
        manager.publish_approval_requested(
            ApprovalRequest(
                session_id="sess-1",
                invocation_id="inv-status",
                tool="needs_approval",
                arguments={"note": "z"},
            )
        )
        listed = manager.list_sessions()
        assert listed[0]["status"] == "pending_approval"
        assert any(
            event.event == "session.status" and event.params.get("status") == "pending_approval"
            for event in events
        )
        assert any(event.event == "approval.requested" for event in events)
    finally:
        manager.close()
        mcp.stop()
        store.close()


def test_queue_survives_reopen(tmp_path: Path) -> None:
    path = tmp_path / "control.sqlite"
    store = ControlStore(path)
    manager, _harness, _events = start_manager(store, "stall")
    try:
        manager.send("sess-1", "op-recover-run", "first")
        manager.submit("sess-1", "op-recover-q", "queued-text", mode="queue")
    finally:
        manager.close()
        store.close()
    restored = ControlStore(path)
    manager2 = SessionManager(restored, FakeHarness("reply"))
    manager2.start()
    try:
        manager2.wait_until_idle(timeout=3.0)
        texts = [item.text for item in manager2.list_messages("sess-1") if item.role == "user"]
        assert "queued-text" in texts
    finally:
        manager2.close()
        restored.close()
