"""S7 acceptance: SIGKILL recovery, orphan reap, resume, and secret hygiene."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import time
from pathlib import Path
from typing import cast

from testing.chat_c1.client import ChatC1Client
from testing.fakes.llm_mock import LlmMock
from testing.s7.support import (
    kill_mybot,
    parse_launch,
    scan_secrets,
    spawn_mybot,
    terminate_mybot,
    wait_health,
    wait_launch_url,
    write_static_ui,
)


def test_sigkill_mid_run_recovers_unknown_and_resume_chat(tmp_path: Path) -> None:
    mock = LlmMock()
    mock.start()
    mock.enqueue("stall")
    data_dir = tmp_path / "data"
    static_dir = write_static_ui(tmp_path / "ui")
    env = {
        "DEEPSEEK_API_KEY": "s7-dummy-model-key",
        "MYBOT_LLM_BASE_URL": mock.base_url,
    }
    proc = spawn_mybot(data_dir, static_dir=static_dir, extra_env=env)
    session_id = ""
    try:
        launch_url = wait_launch_url(proc)
        http_url, ws_url, token = parse_launch(launch_url)
        wait_health(http_url)

        async def start_turn() -> str:
            client = ChatC1Client(ws_url, timeout=15.0)
            await client.connect()
            try:
                await client.open_session(token)
                opened = client.session_id
                assert opened is not None
                await client.request(
                    "message.send",
                    {
                        "session_id": opened,
                        "operation_id": "op-s7-kill",
                        "text": "hello-before-kill",
                    },
                )
                mock.wait_for_request(1, timeout_s=20.0)
                return opened
            finally:
                await client.close()

        session_id = asyncio.run(start_turn())
        kill_mybot(proc)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)

    mock.release_stall()
    mock.clear_scripts()
    mock.enqueue("success", text="hello-after-restart")
    restarted = spawn_mybot(data_dir, static_dir=static_dir, extra_env=env)
    try:
        launch_url = wait_launch_url(restarted)
        http_url, ws_url, token = parse_launch(launch_url)
        wait_health(http_url)

        async def resume_chat() -> None:
            client = ChatC1Client(ws_url, timeout=15.0)
            await client.connect()
            try:
                await client.open_session(token, session_id=session_id)
                operation = await client.request(
                    "operation.get",
                    {"session_id": session_id, "operation_id": "op-s7-kill"},
                )
                assert operation["status"] == "unknown"
                await client.request(
                    "message.send",
                    {
                        "session_id": session_id,
                        "operation_id": "op-s7-resume",
                        "text": "hello-again",
                    },
                )
                event = await client.next_event(timeout=20.0)
                while event.get("event") != "reply.terminal":
                    event = await client.next_event(timeout=20.0)
                listed = await client.request("message.list", {"session_id": session_id})
                messages = listed["messages"]
                assert isinstance(messages, list)
                assistant = cast(object, messages[-1])
                assert isinstance(assistant, dict)
                typed = cast(dict[str, object], assistant)
                assert typed["status"] == "completed"
                assert typed["text"] == "hello-after-restart"
            finally:
                await client.close()

        asyncio.run(resume_chat())
        terminate_mybot(restarted)
    finally:
        if restarted.poll() is None:
            restarted.kill()
            restarted.wait(timeout=5)
        mock.stop()


def test_restart_reaps_stopped_dsh_orphan_and_resumes(tmp_path: Path) -> None:
    mock = LlmMock()
    mock.start()
    mock.enqueue("success", text="before-orphan")
    data_dir = tmp_path / "data"
    static_dir = write_static_ui(tmp_path / "ui")
    env = {
        "DEEPSEEK_API_KEY": "s7-dummy-model-key",
        "MYBOT_LLM_BASE_URL": mock.base_url,
    }
    proc = spawn_mybot(data_dir, static_dir=static_dir, extra_env=env)
    dsh_pid = 0
    session_id = ""
    try:
        launch_url = wait_launch_url(proc)
        http_url, ws_url, token = parse_launch(launch_url)
        wait_health(http_url)

        async def open_and_chat() -> str:
            client = ChatC1Client(ws_url, timeout=15.0)
            await client.connect()
            try:
                await client.open_session(token)
                opened = client.session_id
                assert opened is not None
                await client.request(
                    "message.send",
                    {
                        "session_id": opened,
                        "operation_id": "op-s7-orphan-1",
                        "text": "hello",
                    },
                )
                event = await client.next_event(timeout=20.0)
                while event.get("event") != "reply.terminal":
                    event = await client.next_event(timeout=20.0)
                return opened
            finally:
                await client.close()

        session_id = asyncio.run(open_and_chat())
        loaded = json.loads((data_dir / "children.json").read_text(encoding="utf-8"))
        registry = cast(dict[str, object], loaded)
        children = registry["children"]
        assert isinstance(children, dict) and children
        typed_children = cast(dict[str, object], children)
        first = typed_children.get("dsh")
        assert isinstance(first, dict)
        typed_first = cast(dict[str, object], first)
        pid_value = typed_first["pid"]
        assert isinstance(pid_value, int)
        dsh_pid = pid_value
        os.kill(dsh_pid, signal.SIGSTOP)
        time.sleep(0.1)
        kill_mybot(proc)
        os.kill(dsh_pid, 0)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)

    mock.enqueue("success", text="after-orphan")
    restarted = spawn_mybot(data_dir, static_dir=static_dir, extra_env=env)
    try:
        launch_url = wait_launch_url(restarted)
        http_url, ws_url, token = parse_launch(launch_url)
        wait_health(http_url)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                os.kill(dsh_pid, 0)
            except OSError:
                break
            time.sleep(0.05)
        else:
            os.kill(dsh_pid, signal.SIGKILL)
            raise AssertionError("orphan dsh was not reaped")

        async def resume_chat() -> None:
            client = ChatC1Client(ws_url, timeout=15.0)
            await client.connect()
            try:
                await client.open_session(token, session_id=session_id)
                await client.request(
                    "message.send",
                    {
                        "session_id": session_id,
                        "operation_id": "op-s7-orphan-2",
                        "text": "again",
                    },
                )
                event = await client.next_event(timeout=20.0)
                while event.get("event") != "reply.terminal":
                    event = await client.next_event(timeout=20.0)
                listed = await client.request("message.list", {"session_id": session_id})
                messages = listed["messages"]
                assert isinstance(messages, list)
                assistant = cast(object, messages[-1])
                assert isinstance(assistant, dict)
                typed = cast(dict[str, object], assistant)
                assert typed["text"] == "after-orphan"
            finally:
                await client.close()

        asyncio.run(resume_chat())
        terminate_mybot(restarted)
    finally:
        if restarted.poll() is None:
            restarted.kill()
            restarted.wait(timeout=5)
        mock.stop()


def test_logs_and_sqlite_do_not_contain_token_or_model_key(tmp_path: Path) -> None:
    mock = LlmMock()
    mock.start()
    mock.enqueue("success", text="hygiene")
    data_dir = tmp_path / "data"
    static_dir = write_static_ui(tmp_path / "ui")
    dummy_key = "s7-dummy-model-key-hygiene"
    proc = spawn_mybot(
        data_dir,
        static_dir=static_dir,
        extra_env={
            "DEEPSEEK_API_KEY": dummy_key,
            "MYBOT_LLM_BASE_URL": mock.base_url,
        },
    )
    stderr_text = ""
    stdout_text = ""
    token = ""
    try:
        launch_url = wait_launch_url(proc)
        _http, ws_url, token = parse_launch(launch_url)
        wait_health(_http)

        async def chat() -> None:
            client = ChatC1Client(ws_url, timeout=15.0)
            await client.connect()
            try:
                await client.open_session(token)
                session_id = client.session_id
                assert session_id is not None
                await client.request(
                    "message.send",
                    {
                        "session_id": session_id,
                        "operation_id": "op-s7-hygiene",
                        "text": "hello",
                    },
                )
                event = await client.next_event(timeout=20.0)
                while event.get("event") != "reply.terminal":
                    event = await client.next_event(timeout=20.0)
            finally:
                await client.close()

        asyncio.run(chat())
        terminate_mybot(proc)
        if proc.stdout is not None:
            stdout_text = proc.stdout.read()
        if proc.stderr is not None:
            stderr_text = proc.stderr.read()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        mock.stop()

    log_text = ""
    log_path = data_dir / "mybot.log"
    if log_path.is_file():
        log_text = log_path.read_text(encoding="utf-8")
    assert token
    assert token not in log_text
    assert dummy_key not in log_text
    assert token not in stderr_text
    assert dummy_key not in stderr_text
    scan_secrets(
        data_dir,
        [token, dummy_key],
        [log_text, stderr_text],
    )
    del stdout_text
