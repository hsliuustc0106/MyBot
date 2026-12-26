"""Helpers that start `mybot start` and talk CHAT-C1."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def write_static_ui(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "index.html").write_text(
        "<!doctype html><title>MyBot</title><p>ui-ready</p>",
        encoding="utf-8",
    )
    return directory


def spawn_mybot(
    data_dir: Path,
    *,
    static_dir: Path,
    extra_env: dict[str, str] | None = None,
    harness: str = "dsh",
) -> subprocess.Popen[str]:
    env = os.environ.copy()
    env["MYBOT_NO_OPEN"] = "1"
    env["MYBOT_WEB_UI_DIR"] = str(static_dir)
    env["MYBOT_HARNESS"] = harness
    env["PYTHONPATH"] = os.pathsep.join(
        [str(REPO_ROOT), str(REPO_ROOT / "components"), env.get("PYTHONPATH", "")]
    )
    if extra_env:
        env.update(extra_env)
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "mybot",
            "start",
            "--data-dir",
            str(data_dir),
            "--no-open",
            "--port",
            "0",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def wait_launch_url(proc: subprocess.Popen[str], *, timeout_s: float = 30.0) -> str:
    assert proc.stdout is not None
    deadline = time.monotonic() + timeout_s
    lines: list[str] = []
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            stderr = proc.stderr.read() if proc.stderr is not None else ""
            raise RuntimeError(f"mybot exited {proc.returncode}: {stderr}")
        line = proc.stdout.readline()
        if line == "":
            time.sleep(0.05)
            continue
        lines.append(line)
        if line.startswith("UI: "):
            return line.split(" ", maxsplit=1)[1].strip()
    raise TimeoutError(f"mybot did not print UI url: {''.join(lines)}")


def wait_health(http_url: str, *, timeout_s: float = 10.0) -> None:
    health = http_url.rstrip("/") + "/health"
    deadline = time.monotonic() + timeout_s
    last_error = "no attempt"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(health, timeout=1) as response:
                if int(response.status) == 200:
                    return
        except OSError as exc:
            last_error = str(exc)
        time.sleep(0.05)
    raise TimeoutError(f"health check failed: {last_error}")


def fetch_text(url: str) -> str:
    with urllib.request.urlopen(url, timeout=5) as response:
        return response.read().decode("utf-8")


def terminate_mybot(proc: subprocess.Popen[str], *, timeout_s: float = 10.0) -> int:
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
    try:
        return proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)
        raise


def kill_mybot(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is None:
        os.kill(proc.pid, signal.SIGKILL)
    proc.wait(timeout=5)


def parse_launch(url: str) -> tuple[str, str, str]:
    from urllib.parse import parse_qs, urlparse

    parsed = urlparse(url)
    token = parse_qs(parsed.query).get("token", [""])[0]
    http_url = f"{parsed.scheme}://{parsed.netloc}"
    ws_url = f"ws://{parsed.netloc}"
    return http_url, ws_url, token


def scan_secrets(data_dir: Path, secrets: list[str], extra_texts: list[str]) -> None:
    blobs: list[bytes] = []
    for path in data_dir.rglob("*"):
        if path.is_file():
            blobs.append(path.read_bytes())
    haystacks = blobs + [text.encode("utf-8") for text in extra_texts]
    for secret in secrets:
        needle = secret.encode("utf-8")
        for blob in haystacks:
            if needle in blob:
                raise AssertionError("secret appeared in logs or data files")
