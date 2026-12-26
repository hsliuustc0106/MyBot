"""Stop vs Final arbitration: one terminal state and one assistant row."""

from __future__ import annotations

import threading
from pathlib import Path

from control_store.api import ControlStore, TerminalOutcome


def _finish_stop(store: ControlStore, session_id: str, run_id: str) -> None:
    store.request_stop(session_id, run_id)
    store.commit_terminal(
        run_id,
        TerminalOutcome(status="cancelled", draft_text="partial"),
    )


def _finish_final(store: ControlStore, run_id: str) -> None:
    store.commit_terminal(
        run_id,
        TerminalOutcome(status="completed", text="final-text", draft_text="final-text"),
    )


def test_stop_before_final_commits_cancelled(store: ControlStore) -> None:
    accepted = store.accept_send("sess-1", "op-1", "hello")
    store.mark_running(accepted.run_id)
    _finish_stop(store, "sess-1", accepted.run_id)
    _finish_final(store, accepted.run_id)
    run = store.get_run(accepted.run_id)
    assert run.status == "cancelled"
    assert store.assistant_message_count(accepted.run_id) == 1
    assistant = [
        item for item in store.list_visible_messages("sess-1") if item.role == "assistant"
    ][0]
    assert assistant.status == "cancelled"
    assert assistant.text is None


def test_final_before_stop_keeps_completed(store: ControlStore) -> None:
    accepted = store.accept_send("sess-1", "op-1", "hello")
    store.mark_running(accepted.run_id)
    _finish_final(store, accepted.run_id)
    stop = store.request_stop("sess-1", accepted.run_id)
    assert stop.status == "idle"
    run = store.get_run(accepted.run_id)
    assert run.status == "completed"
    assert store.assistant_message_count(accepted.run_id) == 1
    assistant = [
        item for item in store.list_visible_messages("sess-1") if item.role == "assistant"
    ][0]
    assert assistant.status == "completed"
    assert assistant.text == "final-text"


def test_stop_requested_forces_cancelled_even_if_harness_completed(store: ControlStore) -> None:
    accepted = store.accept_send("sess-1", "op-1", "hello")
    store.mark_running(accepted.run_id)
    store.request_stop("sess-1", accepted.run_id)
    result = store.commit_terminal(
        accepted.run_id,
        TerminalOutcome(status="completed", text="late-final", draft_text="late-final"),
    )
    assert result.status == "cancelled"
    assistant = [
        item for item in store.list_visible_messages("sess-1") if item.role == "assistant"
    ][0]
    assert assistant.text is None


def test_barrier_stress_exactly_one_terminal(tmp_path: Path) -> None:
    path = tmp_path / "control.sqlite"
    store = ControlStore(path)
    try:
        for index in range(1000):
            session_id = f"sess-{index}"
            operation_id = f"op-{index}"
            accepted = store.accept_send(session_id, operation_id, "hello")
            store.mark_running(accepted.run_id)
            barrier = threading.Barrier(2)
            errors: list[BaseException] = []

            def stop_worker(
                run_id: str = accepted.run_id,
                sid: str = session_id,
                ready: threading.Barrier = barrier,
                caught: list[BaseException] = errors,
            ) -> None:
                try:
                    ready.wait()
                    _finish_stop(store, sid, run_id)
                except BaseException as exc:
                    caught.append(exc)

            def final_worker(
                run_id: str = accepted.run_id,
                ready: threading.Barrier = barrier,
                caught: list[BaseException] = errors,
            ) -> None:
                try:
                    ready.wait()
                    _finish_final(store, run_id)
                except BaseException as exc:
                    caught.append(exc)

            threads = (
                threading.Thread(target=stop_worker),
                threading.Thread(target=final_worker),
            )
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            assert errors == []
            run = store.get_run(accepted.run_id)
            assert run.status in {"completed", "cancelled"}
            assert store.assistant_message_count(accepted.run_id) == 1
            assistants = [
                item for item in store.list_visible_messages(session_id) if item.role == "assistant"
            ]
            assert len(assistants) == 1
            assert assistants[0].status == run.status
            if run.status == "cancelled":
                assert assistants[0].text is None
            else:
                assert assistants[0].text == "final-text"
    finally:
        store.close()
