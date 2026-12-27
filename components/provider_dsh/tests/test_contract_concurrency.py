from __future__ import annotations

import os
import signal
import threading
import time
from typing import cast

from testing.fakes.llm_mock import LlmMock

from provider_dsh.api import DshHarness
from provider_dsh.jsonutil import JsonDict


def _prompt_worker(
    harness: DshHarness,
    binding_id: str,
    text: str,
    bucket: dict[str, object],
) -> threading.Thread:
    def _run() -> None:
        try:
            bucket["result"] = harness.prompt_binding(binding_id, text)
            bucket["ok"] = True
        except Exception as exc:
            bucket["ok"] = False
            bucket["error"] = exc

    worker = threading.Thread(target=_run, daemon=True)
    worker.start()
    return worker


def _stop_reason(bucket: dict[str, object]) -> object:
    result = bucket.get("result")
    if isinstance(result, dict):
        typed = cast(JsonDict, result)
        return typed.get("stopReason")
    return None


def test_dual_session_prompt_and_cancel_isolation(harness: DshHarness, llm_mock: LlmMock) -> None:
    bind_a = harness.open_session("sess-a")
    bind_b = harness.open_session("sess-b")
    assert bind_a != bind_b

    llm_mock.enqueue("success", text="alpha-only")
    first = harness.prompt_binding(bind_a, "remember-alpha")
    llm_mock.enqueue("success", text="beta-only")
    second = harness.prompt_binding(bind_b, "remember-beta")
    assert first.get("stopReason") == "end_turn"
    assert second.get("stopReason") == "end_turn"
    mixed = False
    for body in llm_mock.requests:
        blob = str(body)
        if "remember-alpha" in blob and "remember-beta" in blob:
            mixed = True
    assert mixed is False

    llm_mock.requests.clear()
    llm_mock.clear_scripts()
    llm_mock.enqueue("stall", after_stall="success", text="after-a")
    llm_mock.enqueue("stall", after_stall="success", text="after-b")
    bucket_a: dict[str, object] = {}
    bucket_b: dict[str, object] = {}
    worker_a = _prompt_worker(harness, bind_a, "cancel-a", bucket_a)
    worker_b = _prompt_worker(harness, bind_b, "keep-b", bucket_b)
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline and len(llm_mock.requests) < 2:
        time.sleep(0.01)
    assert len(llm_mock.requests) == 2
    harness.cancel_binding(bind_a)
    worker_a.join(timeout=5)
    assert _stop_reason(bucket_a) == "cancelled"
    assert "ok" not in bucket_b
    llm_mock.release_stall()
    worker_a.join(timeout=10)
    worker_b.join(timeout=10)
    assert bucket_b.get("ok") is True
    assert _stop_reason(bucket_b) == "end_turn"


def test_process_kill_fails_both_sessions(harness: DshHarness, llm_mock: LlmMock) -> None:
    bind_a = harness.open_session("sess-a")
    bind_b = harness.open_session("sess-b")
    llm_mock.enqueue("stall")
    llm_mock.enqueue("stall")
    bucket_a: dict[str, object] = {}
    bucket_b: dict[str, object] = {}
    worker_a = _prompt_worker(harness, bind_a, "kill-a", bucket_a)
    worker_b = _prompt_worker(harness, bind_b, "kill-b", bucket_b)
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline and len(llm_mock.requests) < 1:
        time.sleep(0.01)
    os.kill(harness.pid, signal.SIGKILL)
    worker_a.join(timeout=10)
    worker_b.join(timeout=10)
    assert bucket_a.get("ok") is False
    assert bucket_b.get("ok") is False
