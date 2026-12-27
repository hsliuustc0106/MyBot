from __future__ import annotations

import json
import os
import statistics
import threading
import time
from pathlib import Path
from typing import cast

from testing.fakes.llm_mock import LlmMock

from provider_dsh.acp import AcpClient
from provider_dsh.api import DshHarness
from provider_dsh.jsonutil import JsonDict
from provider_dsh.setup_dsh import ensure_runtime, resolve_node


def _ms(start: float) -> float:
    return round((time.monotonic() - start) * 1000.0, 1)


def _as_float(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError("expected a number")
    return float(value)


def _client(harness: DshHarness) -> AcpClient:
    client = object.__getattribute__(harness, "_client")
    if not isinstance(client, AcpClient):
        raise RuntimeError("dsh client is not running")
    return client


def _prompt_thread(
    client: AcpClient,
    binding: str,
    text: str,
    bucket: dict[str, object],
) -> threading.Thread:
    def _run() -> None:
        started = time.monotonic()
        try:
            result = client.prompt(binding, text)
            bucket["ok"] = True
            bucket["result"] = result
        except Exception as exc:
            bucket["ok"] = False
            bucket["error"] = f"{type(exc).__name__}: {exc}"
        bucket["elapsed_ms"] = _ms(started)

    worker = threading.Thread(target=_run, daemon=True)
    worker.start()
    return worker


def _stop(bucket: dict[str, object]) -> object:
    result = bucket.get("result")
    if isinstance(result, dict):
        typed = cast(JsonDict, result)
        return typed.get("stopReason")
    return None


def run_trial(root: Path, trial: int) -> dict[str, object]:
    mock = LlmMock()
    mock.start()
    workspace = root / f"workspace-{trial}"
    workspace.mkdir()
    harness = DshHarness(
        dsh_home=root / f"dsh-home-{trial}",
        workspace=workspace,
        llm_base_url=mock.base_url,
        api_key="dummy-dsh-key",
    )
    report: dict[str, object] = {"trial": trial}
    try:
        harness.start()
        client = _client(harness)
        bind_a = harness.open_session("sess-a")
        bind_b = harness.open_session("sess-b")
        report["case1_distinct"] = bind_a != bind_b
        mock.enqueue("success", text="alpha-only")
        result_a = client.prompt(bind_a, "remember-alpha")
        mock.enqueue("success", text="beta-only")
        result_b = client.prompt(bind_b, "remember-beta")
        report["case1_prompt_a_stop"] = result_a.get("stopReason")
        report["case1_prompt_b_stop"] = result_b.get("stopReason")
        blobs = [json.dumps(body, ensure_ascii=False) for body in mock.requests]
        report["case1_requests"] = len(mock.requests)
        report["case1_isolated"] = any("remember-alpha" in item for item in blobs) and any(
            "remember-beta" in item for item in blobs
        )
        report["case1_mixed"] = any(
            "remember-alpha" in item and "remember-beta" in item for item in blobs
        )

        mock.requests.clear()
        mock.clear_scripts()
        mock.enqueue("stall")
        mock.enqueue("stall")
        bucket_a: dict[str, object] = {}
        bucket_b: dict[str, object] = {}
        started = time.monotonic()
        worker_a = _prompt_thread(client, bind_a, "concurrent-a", bucket_a)
        worker_b = _prompt_thread(client, bind_b, "concurrent-b", bucket_b)
        second_at: float | None = None
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            if len(mock.requests) >= 2:
                second_at = time.monotonic()
                break
            time.sleep(0.01)
        report["case2_requests"] = len(mock.requests)
        report["case2_second_request_ms"] = (
            None if second_at is None else round((second_at - started) * 1000.0, 1)
        )
        mock.release_stall()
        worker_a.join(timeout=10)
        worker_b.join(timeout=10)

        mock.requests.clear()
        mock.clear_scripts()
        mock.reset_stall()
        mock.enqueue("stall", after_stall="success", text="after-a")
        mock.enqueue("stall", after_stall="success", text="after-b")
        bucket_ca: dict[str, object] = {}
        bucket_cb: dict[str, object] = {}
        worker_ca = _prompt_thread(client, bind_a, "cancel-a", bucket_ca)
        worker_cb = _prompt_thread(client, bind_b, "keep-b", bucket_cb)
        wait_deadline = time.monotonic() + 8.0
        while time.monotonic() < wait_deadline and len(mock.requests) < 2:
            time.sleep(0.01)
        report["case3_requests"] = len(mock.requests)
        cancel_started = time.monotonic()
        client.cancel(bind_a)
        worker_ca.join(timeout=5)
        report["case3_cancel_to_a_ms"] = _ms(cancel_started)
        report["case3_a_stop"] = _stop(bucket_ca)
        mock.release_stall()
        worker_ca.join(timeout=10)
        worker_cb.join(timeout=10)
        report["case3_b_stop"] = _stop(bucket_cb)
        report["case3_b_ok"] = bucket_cb.get("ok")

        mock.requests.clear()
        mock.clear_scripts()
        mock.enqueue("slow_success", text="seq-a", delay_s=0.2)
        mock.enqueue("slow_success", text="seq-b", delay_s=0.2)
        seq_started = time.monotonic()
        client.prompt(bind_a, "seq-a")
        client.prompt(bind_b, "seq-b")
        report["sequential_wall_ms"] = _ms(seq_started)
        mock.enqueue("slow_success", text="par-a", delay_s=0.2)
        mock.enqueue("slow_success", text="par-b", delay_s=0.2)
        par_a: dict[str, object] = {}
        par_b: dict[str, object] = {}
        par_started = time.monotonic()
        worker_pa = _prompt_thread(client, bind_a, "par-a", par_a)
        worker_pb = _prompt_thread(client, bind_b, "par-b", par_b)
        worker_pa.join(timeout=10)
        worker_pb.join(timeout=10)
        report["concurrent_wall_ms"] = _ms(par_started)

        mock.requests.clear()
        mock.clear_scripts()
        mock.reset_stall()
        mock.enqueue("stall")
        mock.enqueue("stall")
        bucket_ka: dict[str, object] = {}
        bucket_kb: dict[str, object] = {}
        worker_ka = _prompt_thread(client, bind_a, "kill-a", bucket_ka)
        worker_kb = _prompt_thread(client, bind_b, "kill-b", bucket_kb)
        wait_deadline = time.monotonic() + 8.0
        while time.monotonic() < wait_deadline and len(mock.requests) < 1:
            time.sleep(0.01)
        report["case4_requests"] = len(mock.requests)
        kill_started = time.monotonic()
        os.kill(harness.pid, 9)
        worker_ka.join(timeout=10)
        worker_kb.join(timeout=10)
        report["case4_kill_wait_ms"] = _ms(kill_started)
        report["case4_a_ok"] = bucket_ka.get("ok")
        report["case4_b_ok"] = bucket_kb.get("ok")
        return report
    finally:
        harness.kill()
        mock.stop()


def main() -> None:
    ensure_runtime()
    print("node", resolve_node(), flush=True)
    root = Path("/tmp/p2-dsh-probe")
    if root.exists():
        for child in sorted(root.rglob("*"), reverse=True):
            if child.is_file() or child.is_symlink():
                child.unlink()
            elif child.is_dir():
                child.rmdir()
    root.mkdir(parents=True, exist_ok=True)
    trials = [run_trial(root, index) for index in range(1, 6)]
    second = [
        _as_float(item["case2_second_request_ms"])
        for item in trials
        if isinstance(item["case2_second_request_ms"], float)
    ]
    sequential = [_as_float(item["sequential_wall_ms"]) for item in trials]
    concurrent = [_as_float(item["concurrent_wall_ms"]) for item in trials]
    cancel_ms = [_as_float(item["case3_cancel_to_a_ms"]) for item in trials]
    kill_ms = [_as_float(item["case4_kill_wait_ms"]) for item in trials]
    summary = {
        "trials": trials,
        "case2_second_request_median_ms": statistics.median(second) if second else None,
        "sequential_median_ms": statistics.median(sequential),
        "concurrent_median_ms": statistics.median(concurrent),
        "case3_cancel_median_ms": statistics.median(cancel_ms),
        "case4_kill_median_ms": statistics.median(kill_ms),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
