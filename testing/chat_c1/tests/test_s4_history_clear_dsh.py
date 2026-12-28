"""history.clear closes, flock-deletes, and drops the real DSH session."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from control_store.api import ControlStore
from harness.api import HarnessNotFound
from provider_dsh.api import DshHarness, find_session_dir
from session_manager.api import SessionManager
from testing.chat_c1.contract_support import contract_target, opened_client
from testing.fakes.llm_mock import LlmMock

pytestmark = pytest.mark.usefixtures("patched_dsh_runtime")


def test_history_clear_deletes_real_dsh_session(llm_mock: LlmMock) -> None:
    async def body() -> None:
        llm_mock.enqueue("success", text="hello from fake")
        async with contract_target("reply", harness="dsh", llm_mock=llm_mock) as (url, gateway):
            assert gateway is not None
            client = await opened_client(url, timeout=15.0)
            try:
                await client.send_and_collect_terminal("hello", operation_id="op-clear-dsh")
                manager = gateway.manager
                harness = manager.harness
                session_id = client.session_id or "sess-1"
                binding = manager.store.get_harness_binding(session_id)
                assert binding is not None and binding.binding_id
                home = getattr(harness, "dsh_home", None)
                assert home is not None
                assert find_session_dir(home, binding.binding_id) is not None
                old_binding = binding.binding_id
                await client.request("history.clear", {"session_id": session_id})
                listed = await client.request("message.list", {"session_id": session_id})
                assert listed["messages"] == []
                assert find_session_dir(home, old_binding) is None
                with pytest.raises(HarnessNotFound):
                    harness.resume_session(session_id, old_binding)
                llm_mock.enqueue("success", text="after-clear")
                _result, _deltas, terminal = await client.send_and_collect_terminal(
                    "again",
                    operation_id="op-after-clear",
                )
                params = terminal["params"]
                assert isinstance(params, dict)
                assert params["status"] == "completed"
            finally:
                await client.close()

    asyncio.run(body())


def test_reclaim_orphan_dsh_directory_after_restart(tmp_path: Path, llm_mock: LlmMock) -> None:
    db_path = tmp_path / "control.sqlite"
    home = tmp_path / "dsh-home"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = ControlStore(db_path)
    harness = DshHarness(
        dsh_home=home,
        workspace=workspace,
        llm_base_url=llm_mock.base_url,
    )
    harness.start()
    manager = SessionManager(store, harness)
    manager.start()
    kept = store.get_harness_binding("sess-1")
    assert kept is not None and kept.binding_id
    kept_binding = kept.binding_id
    orphan_binding = harness.open_session("orphan-sess")
    assert find_session_dir(home, orphan_binding) is not None
    manager.close()
    harness.stop()
    store.close()

    restarted_store = ControlStore(db_path)
    restarted = DshHarness(
        dsh_home=home,
        workspace=workspace,
        llm_base_url=llm_mock.base_url,
    )
    restarted.start()
    restarted_manager = SessionManager(restarted_store, restarted)
    try:
        listed_before_start = restarted.list_bindings()
        assert orphan_binding in listed_before_start
        assert kept_binding in listed_before_start
        restarted_manager.start()
        assert find_session_dir(home, orphan_binding) is None
        assert orphan_binding not in restarted.list_bindings()
        restored = restarted_store.get_harness_binding("sess-1")
        assert restored is not None
        assert restored.binding_id == kept_binding
        assert find_session_dir(home, kept_binding) is not None
        assert kept_binding in restarted.list_bindings()
    finally:
        restarted_manager.close()
        restarted.stop()
        restarted_store.close()


def test_start_ignores_session_directory_symlink(tmp_path: Path, llm_mock: LlmMock) -> None:
    db_path = tmp_path / "control.sqlite"
    home = tmp_path / "dsh-home"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = ControlStore(db_path)
    harness = DshHarness(
        dsh_home=home,
        workspace=workspace,
        llm_base_url=llm_mock.base_url,
    )
    harness.start()
    manager = SessionManager(store, harness)
    try:
        manager.start()
        kept = store.get_harness_binding("sess-1")
        assert kept is not None and kept.binding_id
        kept_binding = kept.binding_id
        sessions_root = home / "sessions"
        project = next(path for path in sessions_root.iterdir() if path.is_dir())
        target = tmp_path / "outside"
        target.mkdir()
        marker = target / "keep.txt"
        marker.write_text("keep", encoding="utf-8")
        link = project / "linked-session"
        link.symlink_to(target, target_is_directory=True)
        manager.start()
        assert link.is_symlink()
        assert marker.read_text(encoding="utf-8") == "keep"
        restored = store.get_harness_binding("sess-1")
        assert restored is not None
        assert restored.binding_id == kept_binding
        assert find_session_dir(home, kept_binding) is not None
        assert "linked-session" not in harness.list_bindings()
    finally:
        manager.close()
        harness.stop()
        store.close()


def test_start_ignores_symlinked_project_directory(tmp_path: Path, llm_mock: LlmMock) -> None:
    db_path = tmp_path / "control.sqlite"
    home = tmp_path / "dsh-home"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = ControlStore(db_path)
    harness = DshHarness(
        dsh_home=home,
        workspace=workspace,
        llm_base_url=llm_mock.base_url,
    )
    harness.start()
    manager = SessionManager(store, harness)
    try:
        manager.start()
        kept = store.get_harness_binding("sess-1")
        assert kept is not None and kept.binding_id
        kept_binding = kept.binding_id
        outside = tmp_path / "outside-proj"
        session_dir = outside / "sess-a"
        session_dir.mkdir(parents=True)
        marker = session_dir / "keep.txt"
        marker.write_text("keep", encoding="utf-8")
        link = home / "sessions" / "linked-proj"
        link.symlink_to(outside, target_is_directory=True)
        manager.start()
        assert link.is_symlink()
        assert session_dir.is_dir()
        assert marker.read_text(encoding="utf-8") == "keep"
        restored = store.get_harness_binding("sess-1")
        assert restored is not None
        assert restored.binding_id == kept_binding
        assert find_session_dir(home, kept_binding) is not None
        assert "sess-a" not in harness.list_bindings()
    finally:
        manager.close()
        harness.stop()
        store.close()


def test_start_ignores_symlinked_sessions_root(tmp_path: Path, llm_mock: LlmMock) -> None:
    db_path = tmp_path / "control.sqlite"
    home = tmp_path / "dsh-home"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = ControlStore(db_path)
    harness = DshHarness(
        dsh_home=home,
        workspace=workspace,
        llm_base_url=llm_mock.base_url,
    )
    harness.start()
    manager = SessionManager(store, harness)
    manager.start()
    kept = store.get_harness_binding("sess-1")
    assert kept is not None and kept.binding_id
    manager.close()
    harness.stop()
    sessions_root = home / "sessions"
    moved = tmp_path / "moved-sessions"
    sessions_root.rename(moved)
    outside = tmp_path / "outside-sessions"
    session_dir = outside / "proj" / "sess-a"
    session_dir.mkdir(parents=True)
    marker = session_dir / "keep.txt"
    marker.write_text("keep", encoding="utf-8")
    sessions_root.symlink_to(outside, target_is_directory=True)
    restarted = DshHarness(
        dsh_home=home,
        workspace=workspace,
        llm_base_url=llm_mock.base_url,
    )
    restarted.start()
    restarted_manager = SessionManager(store, restarted)
    try:
        restarted_manager.start()
        assert sessions_root.is_symlink()
        assert session_dir.is_dir()
        assert marker.read_text(encoding="utf-8") == "keep"
        restored = store.get_harness_binding("sess-1")
        assert restored is not None
        assert restored.binding_id
        assert "sess-a" not in restarted.list_bindings()
        assert find_session_dir(home, "sess-a") is None
    finally:
        restarted_manager.close()
        restarted.stop()
        store.close()
