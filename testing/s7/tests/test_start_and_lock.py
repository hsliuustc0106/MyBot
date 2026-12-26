"""S7 acceptance: one-command start, SIGTERM, and single-instance lock."""

from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path
from typing import cast

from testing.chat_c1.client import ChatC1Client
from testing.fakes.llm_mock import LlmMock
from testing.s7.support import (
    REPO_ROOT,
    fetch_text,
    parse_launch,
    spawn_mybot,
    terminate_mybot,
    wait_health,
    wait_launch_url,
    write_static_ui,
)


def test_uv_run_mybot_start_prints_ui_url(tmp_path: Path) -> None:
    mock = LlmMock()
    mock.start()
    data_dir = tmp_path / "data"
    static_dir = write_static_ui(tmp_path / "ui")
    env = os.environ.copy()
    env["MYBOT_NO_OPEN"] = "1"
    env["MYBOT_WEB_UI_DIR"] = str(static_dir)
    env["DEEPSEEK_API_KEY"] = "s7-dummy-model-key"
    env["MYBOT_LLM_BASE_URL"] = mock.base_url
    proc = subprocess.Popen(
        [
            "uv",
            "run",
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
    try:
        launch_url = wait_launch_url(proc)
        assert "token=" in launch_url
        terminate_mybot(proc)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        mock.stop()


def test_mybot_start_serves_ui_chat_and_stops_on_sigterm(tmp_path: Path) -> None:
    mock = LlmMock()
    mock.start()
    mock.enqueue("success", text="hello from s7")
    data_dir = tmp_path / "data"
    static_dir = write_static_ui(tmp_path / "ui")
    proc = spawn_mybot(
        data_dir,
        static_dir=static_dir,
        extra_env={
            "DEEPSEEK_API_KEY": "s7-dummy-model-key",
            "MYBOT_LLM_BASE_URL": mock.base_url,
        },
    )
    try:
        launch_url = wait_launch_url(proc)
        http_url, ws_url, token = parse_launch(launch_url)
        assert http_url.startswith("http://127.0.0.1:")
        wait_health(http_url)
        page = fetch_text(http_url + "/")
        assert "ui-ready" in page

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
                        "operation_id": "op-s7-start",
                        "text": "hello",
                    },
                )
                terminal = await client.next_event(timeout=20.0)
                while terminal.get("event") != "reply.terminal":
                    terminal = await client.next_event(timeout=20.0)
                listed = await client.request("message.list", {"session_id": session_id})
                messages = listed["messages"]
                assert isinstance(messages, list)
                assistant = cast(object, messages[-1])
                assert isinstance(assistant, dict)
                typed = cast(dict[str, object], assistant)
                assert typed["status"] == "completed"
                assert typed["text"] == "hello from s7"
            finally:
                await client.close()

        asyncio.run(chat())
        code = terminate_mybot(proc)
        assert code == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        mock.stop()


def test_second_instance_rejected_until_first_exits(tmp_path: Path) -> None:
    mock = LlmMock()
    mock.start()
    data_dir = tmp_path / "data"
    static_dir = write_static_ui(tmp_path / "ui")
    env = {
        "DEEPSEEK_API_KEY": "s7-dummy-model-key",
        "MYBOT_LLM_BASE_URL": mock.base_url,
    }
    first = spawn_mybot(data_dir, static_dir=static_dir, extra_env=env)
    try:
        wait_launch_url(first)
        second = spawn_mybot(data_dir, static_dir=static_dir, extra_env=env)
        try:
            code = second.wait(timeout=15)
            stderr = second.stderr.read() if second.stderr is not None else ""
            assert code != 0
            assert "数据目录" in stderr
        finally:
            if second.poll() is None:
                second.kill()
                second.wait(timeout=5)
        terminate_mybot(first)
        third = spawn_mybot(data_dir, static_dir=static_dir, extra_env=env)
        try:
            wait_launch_url(third)
            terminate_mybot(third)
        finally:
            if third.poll() is None:
                third.kill()
                third.wait(timeout=5)
    finally:
        if first.poll() is None:
            first.kill()
            first.wait(timeout=5)
        mock.stop()
