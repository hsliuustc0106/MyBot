"""P2-2 production backend: dual session isolation, cancel, queue, recovery."""

from __future__ import annotations

import asyncio
from typing import cast

from gateway_local.api import GatewayLocal
from testing.chat_c1.client import ChatC1Client
from testing.chat_c1.contract_support import TOKEN, contract_target
from testing.chat_c1.errors import RequestTimeoutError, RpcError
from testing.fakes.harness_fake import FakeHarness

JsonObject = dict[str, object]


def _fake_harness(gateway: GatewayLocal) -> FakeHarness:
    harness = gateway.manager.harness
    assert isinstance(harness, FakeHarness)
    return harness


def test_dual_session_streams_do_not_cross() -> None:
    async def body() -> None:
        async with contract_target("slow_reply") as (url, gateway):
            first = ChatC1Client(url, timeout=4.0)
            second = ChatC1Client(url, timeout=4.0)
            try:
                await first.connect()
                await first.open_session(TOKEN, features=["session.multi"])
                created = await first.create_session("op-dual-create", title="B")
                other_id = created["session_id"]
                assert isinstance(other_id, str)
                assert gateway is not None
                harness = _fake_harness(gateway)
                harness.session_scripts["sess-1"] = "slow_reply"
                harness.session_scripts[other_id] = "reply"
                harness.session_reply_texts["sess-1"] = "slow-aaa-text"
                harness.session_reply_texts[other_id] = "fast-b"
                await first.request("message.list", {"session_id": "sess-1"})
                await second.connect()
                await second.open_session(TOKEN, features=["session.multi"], session_id=other_id)
                await first.send_message("alpha", "op-dual-a", session_id="sess-1")
                await second.send_message("beta", "op-dual-b", session_id=other_id)
                first_text = ""
                second_text = ""
                first_done = False
                second_done = False
                second_finished_first = False
                deadline = asyncio.get_running_loop().time() + 4.0
                while asyncio.get_running_loop().time() < deadline and not (
                    first_done and second_done
                ):
                    if not second_done:
                        try:
                            event = await second.next_event(timeout=0.05)
                        except RequestTimeoutError:
                            event = None
                        if event is not None:
                            params = event.get("params")
                            if event.get("event") == "message.delta" and isinstance(params, dict):
                                typed = cast(JsonObject, params)
                                assert typed.get("session_id") == other_id
                                delta = typed.get("delta")
                                if isinstance(delta, str):
                                    second_text += delta
                            if event.get("event") == "reply.terminal":
                                if not first_done:
                                    second_finished_first = True
                                second_done = True
                    if not first_done:
                        try:
                            event = await first.next_event(timeout=0.05)
                        except RequestTimeoutError:
                            event = None
                        if event is not None:
                            params = event.get("params")
                            if event.get("event") == "message.delta" and isinstance(params, dict):
                                typed = cast(JsonObject, params)
                                assert typed.get("session_id") == "sess-1"
                                delta = typed.get("delta")
                                if isinstance(delta, str):
                                    first_text += delta
                            if event.get("event") == "reply.terminal":
                                first_done = True
                assert first_done and second_done
                assert second_finished_first
                assert first_text == "slow-aaa-text"
                assert second_text == "fast-b"
            finally:
                await first.close()
                await second.close()

    asyncio.run(body())


def test_cancel_one_session_does_not_stop_the_other() -> None:
    async def body() -> None:
        async with contract_target("stall") as (url, gateway):
            first = ChatC1Client(url, timeout=4.0)
            second = ChatC1Client(url, timeout=4.0)
            try:
                await first.connect()
                await first.open_session(TOKEN, features=["session.multi"])
                created = await first.create_session("op-cancel-create", title="B")
                other_id = created["session_id"]
                assert isinstance(other_id, str)
                assert gateway is not None
                harness = _fake_harness(gateway)
                harness.session_scripts["sess-1"] = "stall"
                harness.session_scripts[other_id] = "slow_reply"
                harness.session_reply_texts[other_id] = "fast-b"
                await first.request("message.list", {"session_id": "sess-1"})
                await second.connect()
                await second.open_session(TOKEN, features=["session.multi"], session_id=other_id)
                await first.send_message("alpha", "op-cancel-a", session_id="sess-1")
                await second.send_message("beta", "op-cancel-b", session_id=other_id)
                snap = gateway.manager.sync_state(other_id)
                assert snap.state == "running"
                await first.request("reply.stop", {"session_id": "sess-1"})
                cancelled = None
                deadline = asyncio.get_running_loop().time() + 3.0
                while asyncio.get_running_loop().time() < deadline:
                    event = await first.next_event(timeout=1.0)
                    if event.get("event") == "reply.terminal":
                        cancelled = event
                        break
                assert cancelled is not None
                params = cancelled["params"]
                assert isinstance(params, dict)
                typed = cast(JsonObject, params)
                assert typed["status"] == "cancelled"
                message = typed.get("message")
                assert isinstance(message, dict)
                assert "text" not in message
                completed = None
                deadline = asyncio.get_running_loop().time() + 3.0
                while asyncio.get_running_loop().time() < deadline:
                    event = await second.next_event(timeout=1.0)
                    if event.get("event") == "reply.terminal":
                        completed = event
                        break
                assert completed is not None
                completed_params = completed["params"]
                assert isinstance(completed_params, dict)
                typed_completed = cast(JsonObject, completed_params)
                assert typed_completed["status"] == "completed"
                history = await first.request("message.list", {"session_id": "sess-1"})
                messages = history["messages"]
                assert isinstance(messages, list)
                typed_messages = cast(list[object], messages)
                for entry in typed_messages:
                    if not isinstance(entry, dict):
                        continue
                    typed_entry = cast(JsonObject, entry)
                    if typed_entry.get("role") == "assistant":
                        assert "text" not in typed_entry or typed_entry.get("status") == "completed"
                        if typed_entry.get("status") == "cancelled":
                            assert "text" not in typed_entry
                other_history = await second.request("message.list", {"session_id": other_id})
                other_messages = other_history["messages"]
                assert isinstance(other_messages, list)
                typed_other = cast(list[object], other_messages)
                finals: list[JsonObject] = []
                for entry in typed_other:
                    if not isinstance(entry, dict):
                        continue
                    typed_entry = cast(JsonObject, entry)
                    if typed_entry.get("role") == "assistant":
                        finals.append(typed_entry)
                assert finals
                assert finals[-1].get("status") == "completed"
                assert finals[-1].get("text") == "fast-b"
            finally:
                await first.close()
                await second.close()

    asyncio.run(body())


def test_legacy_other_session_still_not_found() -> None:
    async def body() -> None:
        async with contract_target("reply") as (url, _gateway):
            featured = ChatC1Client(url, timeout=3.0)
            plain = ChatC1Client(url, timeout=3.0)
            try:
                await featured.connect()
                await featured.open_session(TOKEN, features=["session.multi"])
                created = await featured.create_session("op-legacy-create", title="B")
                other_id = created["session_id"]
                assert isinstance(other_id, str)
                await plain.connect()
                await plain.open_session(TOKEN)
                try:
                    await plain.request("message.list", {"session_id": other_id})
                except RpcError as exc:
                    assert exc.code == "NOT_FOUND"
                else:
                    raise AssertionError("旧客户端不得访问其他会话")
            finally:
                await featured.close()
                await plain.close()

    asyncio.run(body())
