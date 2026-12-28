"""Cross-session runs, queue drain, interrupt, and pending approval status."""

from __future__ import annotations

import time
from pathlib import Path

from testing.fakes.harness_fake import FakeHarness

from control_store.api import AcceptQueueResult, AcceptSendResult, ControlStore
from host_api.api import open_host_api
from host_mcp.api import ApprovalRequest, HostMcpServer
from session_manager.api import SessionEvent, SessionManager
from session_manager.tests.conftest import start_manager


def test_stop_one_session_leaves_the_other_running(store: ControlStore) -> None:
    manager, harness, _events = start_manager(store, "stall")
    try:
        manager.open_session("sess-2")
        harness.session_scripts["sess-2"] = "reply"
        harness.session_reply_texts["sess-2"] = "fast-b"
        manager.send("sess-1", "op-a", "one")
        manager.send("sess-2", "op-b", "two")
        manager.stop("sess-1")
        assert manager.wait_until_idle(session_id="sess-1")
        assert manager.wait_until_idle(session_id="sess-2", timeout=3.0)
        listed_one = manager.list_messages("sess-1")
        assistant = [item for item in listed_one if item.role == "assistant"]
        assert assistant
        assert assistant[0].status == "cancelled"
        assert assistant[0].text is None
        listed_two = manager.list_messages("sess-2")
        assistants_two = [item for item in listed_two if item.role == "assistant"]
        assert assistants_two
        assert assistants_two[-1].status == "completed"
        assert assistants_two[-1].text == "fast-b"
    finally:
        manager.close()


def test_queue_auto_starts_after_final(store: ControlStore) -> None:
    manager, harness, events = start_manager(store, "slow_reply")
    try:
        manager.send("sess-1", "op-run", "first")
        queued = manager.submit("sess-1", "op-queued", "second", mode="queue")
        assert isinstance(queued, AcceptQueueResult)
        assert queued.queue_id
        listed = manager.list_queue("sess-1")
        assert listed[0]["text"] == "second"
        manager.edit_queue_item("sess-1", str(listed[0]["queue_id"]), "second-edited", "op-edit")
        harness.script = "reply"
        deadline = time.monotonic() + 5.0
        texts: list[str | None] = []
        while time.monotonic() < deadline:
            texts = [item.text for item in manager.list_messages("sess-1") if item.role == "user"]
            if "second-edited" in texts:
                break
            time.sleep(0.05)
        assert "second-edited" in texts
        assert manager.wait_until_idle(timeout=3.0)
        assistants = [item for item in manager.list_messages("sess-1") if item.role == "assistant"]
        assert assistants[0].status == "completed"
        assert assistants[-1].status == "completed"
        assert any(event.event == "queue.updated" for event in events)
    finally:
        manager.close()


def test_stop_does_not_autostart_queue(store: ControlStore) -> None:
    manager, _harness, _events = start_manager(store, "stall")
    try:
        manager.send("sess-1", "op-stop-run", "first")
        queued = manager.submit("sess-1", "op-stop-q", "queued-after-stop", mode="queue")
        assert isinstance(queued, AcceptQueueResult)
        manager.stop("sess-1")
        assert manager.wait_until_idle(session_id="sess-1")
        time.sleep(0.1)
        remaining = manager.list_queue("sess-1")
        assert len(remaining) == 1
        assert remaining[0]["text"] == "queued-after-stop"
        texts = [item.text for item in manager.list_messages("sess-1") if item.role == "user"]
        assert texts == ["first"]
        run = store.get_run("run-op-stop-run")
        assert run.status == "cancelled"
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


def test_interrupt_runs_new_text_before_queued_head(store: ControlStore) -> None:
    manager, harness, _events = start_manager(store, "stall")
    try:
        manager.send("sess-1", "op-int-run", "first")
        queued = manager.submit("sess-1", "op-int-q", "queued-head", mode="queue")
        assert isinstance(queued, AcceptQueueResult)
        harness.script = "reply"
        interrupted = manager.submit("sess-1", "op-int-new", "interrupt-text", mode="interrupt")
        assert isinstance(interrupted, AcceptSendResult)
        assert interrupted.run_id == "run-op-int-new"
        deadline = time.monotonic() + 5.0
        texts: list[str | None] = []
        while time.monotonic() < deadline:
            texts = [item.text for item in manager.list_messages("sess-1") if item.role == "user"]
            if "interrupt-text" in texts:
                break
            time.sleep(0.05)
        assert "interrupt-text" in texts
        interrupt_at = texts.index("interrupt-text")
        if "queued-head" in texts:
            assert texts.index("queued-head") > interrupt_at
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            texts = [item.text for item in manager.list_messages("sess-1") if item.role == "user"]
            if "queued-head" in texts:
                break
            time.sleep(0.05)
        assert manager.wait_until_idle(timeout=3.0)
        texts = [item.text for item in manager.list_messages("sess-1") if item.role == "user"]
        assert texts == ["first", "interrupt-text", "queued-head"]
        assistants = [item for item in manager.list_messages("sess-1") if item.role == "assistant"]
        assert assistants[0].status == "cancelled"
        assert assistants[0].text is None
        assert assistants[-1].status == "completed"
    finally:
        manager.close()


def test_pending_approval_sets_session_status(tmp_path: Path) -> None:
    store = ControlStore(tmp_path / "control.sqlite")
    mcp = HostMcpServer(store, open_host_api(tmp_path / "todos.sqlite"), test_tools=True)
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
    first = manager.send("sess-1", "op-recover-run", "first")
    queued = manager.submit("sess-1", "op-recover-q", "queued-text", mode="queue")
    assert isinstance(queued, AcceptQueueResult)
    manager.close()
    interrupted = store.get_run(first.run_id)
    assert interrupted.status in {"cancelled", "unknown"}
    store.close()
    restored = ControlStore(path)
    manager2 = SessionManager(restored, FakeHarness("reply"))
    manager2.start()
    try:
        assert manager2.wait_until_idle(timeout=3.0)
        recovered = restored.get_run(first.run_id)
        assert recovered.status in {"cancelled", "unknown"}
        queued_run = restored.get_run("run-op-recover-q")
        assert queued_run.status == "completed"
        users = [item.text for item in manager2.list_messages("sess-1") if item.role == "user"]
        assert users.count("queued-text") == 1
        assistants = [item for item in manager2.list_messages("sess-1") if item.role == "assistant"]
        assert assistants[-1].status == "completed"
        assert assistants[-1].text == "hello from fake"
        replay = manager2.submit("sess-1", "op-recover-q", "queued-text", mode="queue")
        assert isinstance(replay, AcceptSendResult)
        assert replay.replayed is True
        users_after = [
            item.text for item in manager2.list_messages("sess-1") if item.role == "user"
        ]
        assert users_after.count("queued-text") == 1
    finally:
        manager2.close()
        restored.close()
