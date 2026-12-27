"""Instance lock, child identity, and PID-reuse guards."""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from testing.s7.support import spawn_mybot, terminate_mybot, wait_launch_url, write_static_ui

from runtime.children import (
    identity_for_pid,
    load_recorded,
    reap_recorded_children,
    record_child,
)
from runtime.instance_lock import InstanceBusy, InstanceLock
from runtime.launch import DEFAULT_DEEPSEEK_BASE_URL, LaunchOptions, start_local, stop_local
from runtime.procinfo import identities_match, read_identity


def test_second_lock_on_same_dir_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "instance.lock"
    first = InstanceLock(path)
    first.acquire()
    second = InstanceLock(path)
    try:
        try:
            second.acquire()
        except InstanceBusy as exc:
            assert "数据目录" in str(exc)
        else:
            raise AssertionError("expected busy lock")
    finally:
        first.release()
    second.acquire()
    second.release()


def test_lock_releases_after_holder_sigkill(tmp_path: Path) -> None:
    path = tmp_path / "instance.lock"
    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            (
                "import fcntl, os, sys, time\n"
                "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)\n"
                "fcntl.flock(fd, fcntl.LOCK_EX)\n"
                "sys.stdout.write('LOCKED\\n')\n"
                "sys.stdout.flush()\n"
                "time.sleep(30)\n"
            ),
            str(path),
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        line = holder.stdout.readline()
        assert line.strip() == "LOCKED"
        blocked = InstanceLock(path)
        try:
            blocked.acquire()
        except InstanceBusy:
            pass
        else:
            blocked.release()
            raise AssertionError("expected busy lock")
        os.kill(holder.pid, signal.SIGKILL)
        holder.wait(timeout=5)
        recovered = InstanceLock(path)
        recovered.acquire()
        recovered.release()
    finally:
        if holder.poll() is None:
            holder.kill()
            holder.wait(timeout=5)


def test_reap_kills_matching_child_and_skips_pid_reuse(tmp_path: Path) -> None:
    linger = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
    )
    other = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
    )
    try:
        identity = identity_for_pid(linger.pid)
        assert identity is not None
        record_child(tmp_path, identity, kind="stub")
        reused = read_identity(other.pid)
        assert reused is not None
        fake = type(identity)(
            pid=other.pid,
            start_time="not-the-real-start-time",
            cmdline=reused.cmdline,
        )
        assert not identities_match(fake, reused)
        reaped = reap_recorded_children(tmp_path, grace_s=1.0)
        assert linger.pid in reaped
        linger.wait(timeout=5)
        assert other.poll() is None
        assert load_recorded(tmp_path) == ()
    finally:
        for proc in (linger, other):
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)


def test_start_reaps_stub_child_that_ignores_stdin_eof(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    static_dir = write_static_ui(tmp_path / "ui")
    stub = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import signal, time; signal.signal(signal.SIGHUP, signal.SIG_IGN); time.sleep(60)",
        ]
    )
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        identity = identity_for_pid(stub.pid)
        assert identity is not None
        record_child(data_dir, identity, kind="stub")
        proc = spawn_mybot(
            data_dir,
            static_dir=static_dir,
            extra_env={"MYBOT_HARNESS": "fake"},
            harness="fake",
        )
        try:
            wait_launch_url(proc)
            stub.wait(timeout=5)
            terminate_mybot(proc)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
    finally:
        if stub.poll() is None:
            stub.kill()
            stub.wait(timeout=5)


def test_reap_ignores_dead_pid(tmp_path: Path) -> None:
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    identity = identity_for_pid(proc.pid)
    assert identity is not None
    record_child(tmp_path, identity)
    proc.kill()
    proc.wait(timeout=5)
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and read_identity(identity.pid) is not None:
        time.sleep(0.05)
    reaped = reap_recorded_children(tmp_path, grace_s=0.2)
    assert reaped == ()
    assert load_recorded(tmp_path) == ()


def test_default_deepseek_base_url_uses_anthropic_messages_path(tmp_path: Path) -> None:
    saved = {
        "MYBOT_LLM_BASE_URL": os.environ.pop("MYBOT_LLM_BASE_URL", None),
        "DEEPSEEK_BASE_URL": os.environ.pop("DEEPSEEK_BASE_URL", None),
        "MYBOT_WEB_UI_DIR": os.environ.get("MYBOT_WEB_UI_DIR"),
    }
    os.environ["MYBOT_WEB_UI_DIR"] = str(write_static_ui(tmp_path / "ui"))
    try:
        assert DEFAULT_DEEPSEEK_BASE_URL == "https://api.deepseek.com/anthropic"

        async def body() -> None:
            server = await start_local(
                LaunchOptions(
                    data_dir=tmp_path / "data",
                    open_browser=False,
                    harness="fake",
                )
            )
            try:
                assert server.runtime.config.llm_base_url == "https://api.deepseek.com/anthropic"
            finally:
                await stop_local(server)

        asyncio.run(body())
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
