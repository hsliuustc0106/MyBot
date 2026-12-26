"""Helpers for CHAT-C1 contract cases."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from control_store.api import ControlStore
from gateway_local.api import GatewayLocal
from session_manager.api import SessionManager
from testing.chat_c1.client import ChatC1Client
from testing.fakes.harness_fake import FakeHarness, ScriptName

TOKEN = "local-dev-token"
REPO_ROOT = Path(__file__).resolve().parents[2]


@asynccontextmanager
async def contract_target(
    script: ScriptName = "reply",
) -> AsyncGenerator[tuple[str, GatewayLocal | None]]:
    override = os.environ.get("CHAT_C1_WS_URL")
    if override:
        yield override, None
        return
    tmp = tempfile.TemporaryDirectory()
    store = ControlStore(Path(tmp.name) / "control.sqlite")
    manager = SessionManager(store, FakeHarness(script, reply_text="hello from fake"))
    gateway = GatewayLocal(manager, token=TOKEN)
    url = await gateway.start()
    try:
        yield url, gateway
    finally:
        await gateway.stop()
        store.close()
        tmp.cleanup()


async def opened_client(url: str) -> ChatC1Client:
    client = ChatC1Client(url, timeout=2.0)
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
) -> tuple[subprocess.Popen[str], str]:
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "gateway_local",
            "--db",
            str(db_path),
            "--token",
            TOKEN,
            "--port",
            str(port),
            "--script",
            script,
        ],
        cwd=str(REPO_ROOT),
        env=_child_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    url = _wait_ready(proc)
    port_text = url.rsplit(":", maxsplit=1)[1]
    _wait_health(f"http://127.0.0.1:{port_text}")
    return proc, url


def kill_gateway(proc: subprocess.Popen[str]) -> None:
    os.kill(proc.pid, signal.SIGKILL)
    proc.wait(timeout=5)
