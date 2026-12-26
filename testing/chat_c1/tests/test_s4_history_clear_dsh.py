"""history.clear closes, flock-deletes, and drops the real DSH session."""

from __future__ import annotations

import asyncio

import pytest

from harness.api import HarnessNotFound
from provider_dsh.api import find_session_dir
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
