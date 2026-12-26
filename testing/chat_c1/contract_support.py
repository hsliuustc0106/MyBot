"""Helpers for CHAT-C1 contract cases."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections.abc import AsyncGenerator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from control_store.api import ControlStore
from gateway_local.api import GatewayLocal
from runtime.api import RuntimeConfig, assemble, start_harness
from session_manager.api import SessionManager
from testing.chat_c1.client import ChatC1Client
from testing.fakes.harness_fake import ScriptName
from testing.fakes.llm_mock import LlmMock

TOKEN = "local-dev-token"
REPO_ROOT = Path(__file__).resolve().parents[2]
HarnessKind = Literal["fake", "dsh"]


@asynccontextmanager
async def contract_target(
    script: ScriptName = "reply",
    *,
    harness: HarnessKind = "fake",
    llm_mock: LlmMock | None = None,
) -> AsyncGenerator[tuple[str, GatewayLocal | None]]:
    override = os.environ.get("CHAT_C1_WS_URL")
    if override:
        yield override, None
        return
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    mock = llm_mock
    owns_mock = False
    if harness == "dsh" and mock is None:
        mock = LlmMock()
        mock.start()
        owns_mock = True
    if harness == "dsh":
        assert mock is not None
        _enqueue_for_script(mock, script)
        assembled = assemble(
            RuntimeConfig(
                db_path=root / "control.sqlite",
                token=TOKEN,
                harness="dsh",
                dsh_home=root / "dsh-home",
                workspace=root / "workspace",
                llm_base_url=mock.base_url,
            )
        )
        assembled.store.startup_recover()
        start_harness(assembled.harness)
        url = await assembled.gateway.start()
        try:
            yield url, assembled.gateway
        finally:
            await assembled.gateway.stop()
            stop = getattr(assembled.harness, "stop", None)
            if callable(stop):
                stop()
            assembled.store.close()
            if owns_mock:
                mock.stop()
            tmp.cleanup()
        return
    store = ControlStore(root / "control.sqlite")
    from testing.fakes.harness_fake import FakeHarness

    manager = SessionManager(store, FakeHarness(script, reply_text="hello from fake"))
    gateway = GatewayLocal(manager, token=TOKEN)
    url = await gateway.start()
    try:
        yield url, gateway
    finally:
        await gateway.stop()
        store.close()
        tmp.cleanup()


def _enqueue_for_script(mock: LlmMock, script: ScriptName) -> None:
    if script in {"stall", "cancel_latency", "late_chunks_after_cancel"}:
        mock.enqueue("stall")
        return
    if script == "fail":
        mock.enqueue("success", text="x")
        return
    mock.enqueue("success", text="hello from fake")


async def opened_client(url: str, *, timeout: float = 2.0) -> ChatC1Client:
    client = ChatC1Client(url, timeout=timeout)
    await client.connect()
    await client.open_session(TOKEN)
    return client


def _child_env() -> dict[str, str]:
    env = os.environ.copy()
    paths = [str(REPO_ROOT), str(REPO_ROOT / "components")]
    existing = env.get("PYTHONPATH")
    if existing:
        paths.append(existing)
    env["PYTHONPATH"] = os.pathsep.join(paths)
    return env


def _wait_ready(proc: subprocess.Popen[str], timeout_s: float = 5.0) -> str:
    deadline = time.monotonic() + timeout_s
    assert proc.stdout is not None
    while time.monotonic() < deadline:
        line = proc.stdout.readline()
        if line.startswith("READY "):
            return line.split(" ", maxsplit=1)[1].strip()
        if proc.poll() is not None:
            stderr = proc.stderr.read() if proc.stderr is not None else ""
            raise RuntimeError(f"gateway 进程提前退出: {stderr}")
    raise TimeoutError("等待 gateway READY 超时")


def _wait_health(http_url: str, timeout_s: float = 5.0) -> None:
    deadline = time.monotonic() + timeout_s
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{http_url}/health", timeout=0.5) as response:
                if response.status == 200:
                    return
        except Exception as exc:
            last_error = exc
        time.sleep(0.05)
    raise TimeoutError(f"gateway /health 未就绪: {last_error}")


def spawn_gateway(
    db_path: Path,
    *,
    port: int = 0,
    script: ScriptName = "stall",
    harness: HarnessKind = "fake",
    dsh_home: Path | None = None,
    workspace: Path | None = None,
    llm_base_url: str | None = None,
    extra_env: dict[str, str] | None = None,
    ready_timeout_s: float = 5.0,
) -> tuple[subprocess.Popen[str], str]:
    command = [
        sys.executable,
        "-m",
        "gateway_local",
        "--db",
        str(db_path),
        "--token",
        TOKEN,
        "--port",
        str(port),
        "--harness",
        harness,
        "--script",
        script,
    ]
    if harness == "dsh":
        if dsh_home is None or workspace is None or llm_base_url is None:
            raise ValueError("dsh gateway requires dsh_home, workspace, and llm_base_url")
        command.extend(
            [
                "--dsh-home",
                str(dsh_home),
                "--workspace",
                str(workspace),
                "--llm-base-url",
                llm_base_url,
            ]
        )
    env = _child_env()
    if extra_env:
        env.update(extra_env)
    proc = subprocess.Popen(
        command,
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    url = _wait_ready(proc, timeout_s=ready_timeout_s)
    port_text = url.rsplit(":", maxsplit=1)[1]
    _wait_health(f"http://127.0.0.1:{port_text}", timeout_s=ready_timeout_s)
    return proc, url


def kill_gateway(proc: subprocess.Popen[str]) -> None:
    with_group = True
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        with_group = False
        if proc.poll() is None:
            os.kill(proc.pid, signal.SIGKILL)
    proc.wait(timeout=5)
    del with_group


def wait_for_path(path: Path, timeout_s: float = 10.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if path.exists() and path.read_text(encoding="utf-8"):
            return
        time.sleep(0.02)
    raise TimeoutError(f"等待文件超时: {path}")


def llm_mock_session() -> Iterator[LlmMock]:
    mock = LlmMock()
    mock.start()
    try:
        yield mock
    finally:
        mock.stop()
