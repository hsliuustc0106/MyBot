"""Persist-barrier failure after streamed text becomes unknown and is not replayed."""

from __future__ import annotations

import asyncio
import os
import stat
from pathlib import Path

import pytest

from provider_dsh.api import find_session_dir
from testing.chat_c1.contract_support import contract_target, opened_client
from testing.fakes.llm_mock import LlmMock

pytestmark = pytest.mark.usefixtures("patched_dsh_runtime")


def _make_tree_readonly(path: Path) -> None:
    for root, dirs, files in os.walk(path):
        for name in files:
            file_path = Path(root) / name
            file_path.chmod(stat.S_IRUSR)
        for name in dirs:
            dir_path = Path(root) / name
            dir_path.chmod(stat.S_IRUSR | stat.S_IXUSR)
    path.chmod(stat.S_IRUSR | stat.S_IXUSR)


def _restore_tree_writable(path: Path) -> None:
    if not path.exists():
        return
    path.chmod(stat.S_IRWXU)
    for root, dirs, files in os.walk(path):
        for name in dirs:
            Path(root, name).chmod(stat.S_IRWXU)
        for name in files:
            Path(root, name).chmod(stat.S_IRUSR | stat.S_IWUSR)


def test_barrier_failure_after_stream_is_unknown_and_not_replayed(llm_mock: LlmMock) -> None:
    async def body() -> None:
        llm_mock.enqueue("slow_success", delay_s=0.8, text="streamed-before-flush")
        async with contract_target("reply", harness="dsh", llm_mock=llm_mock) as (url, gateway):
            assert gateway is not None
            client = await opened_client(url, timeout=15.0)
            target: Path | None = None
            try:
                sent = await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-barrier",
                        "text": "persist-me",
                    },
                )
                llm_mock.wait_for_request(1, timeout_s=15)
                manager = gateway.manager
                harness = manager.harness
                home = getattr(harness, "dsh_home", None)
                assert isinstance(home, Path)
                binding = None
                stored = manager.store.get_harness_binding(client.session_id or "sess-1")
                if stored is not None:
                    binding = stored.binding_id
                session_dir = find_session_dir(home, binding) if binding else None
                target = session_dir if session_dir is not None else home
                _make_tree_readonly(target)
                terminal = None
                deltas: list[object] = []
                for _ in range(40):
                    event = await client.next_event(timeout=15.0)
                    name = event.get("event")
                    if name == "message.delta":
                        deltas.append(event)
                        continue
                    if name == "reply.terminal":
                        terminal = event
                        break
                assert deltas
                assert terminal is not None
                params = terminal["params"]
                assert isinstance(params, dict)
                assert params["status"] == "unknown"
                operation = await client.request(
                    "operation.get",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-barrier",
                    },
                )
                assert operation["status"] == "unknown"
                replay = await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-barrier",
                        "text": "persist-me",
                    },
                )
                assert replay["run_id"] == sent["run_id"]
                listed = await client.request(
                    "message.list",
                    {"session_id": client.session_id},
                )
                messages = listed["messages"]
                assert isinstance(messages, list)
                assert messages[-1]["status"] == "unknown"
            finally:
                if target is not None:
                    _restore_tree_writable(target)
                    home = getattr(gateway.manager.harness, "dsh_home", None)
                    if isinstance(home, Path):
                        _restore_tree_writable(home)
                await client.close()

    asyncio.run(body())
