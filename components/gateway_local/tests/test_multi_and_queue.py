"""Production gateway multi-session routing, queue, and approval status."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import cast

from testing.chat_c1.client import ChatC1Client
from testing.chat_c1.errors import RequestTimeoutError, RpcError

from gateway_local.tests.conftest import TOKEN, running_gateway

JsonObject = dict[str, object]


def test_legacy_client_keeps_single_session_lock(tmp_path: Path) -> None:
    async def body() -> None:
        async with running_gateway(tmp_path, "reply") as (_gateway, client):
            await client.connect()
            opened = await client.open_session(TOKEN)
            assert opened["features"] == []
            try:
                await client.request("session.list", {})
            except RpcError as exc:
                assert exc.code == "INVALID"
                assert exc.message == "unknown method"
            else:
                raise AssertionError("未协商时 session.list 应当失败")
            try:
                await client.request("message.list", {"session_id": "sess-other"})
            except RpcError as exc:
                assert exc.code == "NOT_FOUND"
            else:
                raise AssertionError("未协商时其他会话应当 NOT_FOUND")

    asyncio.run(body())


def test_multi_session_create_and_cross_status(tmp_path: Path) -> None:
    async def body() -> None:
        async with running_gateway(tmp_path, "stall") as (gateway, focused):
            await focused.connect()
            await focused.open_session(TOKEN, features=["session.multi"])
            created = await focused.create_session("op-gw-create", title="另一会话")
            other_id = created["session_id"]
            assert isinstance(other_id, str)
            await focused.request("message.list", {"session_id": "sess-1"})
            other = ChatC1Client(gateway.url, timeout=2.0)
            try:
                await other.connect()
                await other.open_session(TOKEN, features=["session.multi"], session_id=other_id)
                await other.send_message("hello", "op-other-run", session_id=other_id)
                saw_status = False
                leaked = False
                deadline = asyncio.get_running_loop().time() + 2.0
                while asyncio.get_running_loop().time() < deadline:
                    try:
                        event = await focused.next_event(timeout=0.4)
                    except RequestTimeoutError:
                        break
                    name = event.get("event")
                    params = event.get("params")
                    assert isinstance(params, dict)
                    typed = cast(JsonObject, params)
                    if name in {"run.started", "message.delta", "reply.terminal", "state.changed"}:
                        leaked = True
                        break
                    if name == "session.status" and typed.get("session_id") == other_id:
                        saw_status = True
                        if typed.get("status") == "running":
                            break
                assert leaked is False
                assert saw_status
                await other.request("reply.stop", {"session_id": other_id})
            finally:
                await other.close()

    asyncio.run(body())


def test_queue_interrupt_and_busy_without_mode(tmp_path: Path) -> None:
    async def body() -> None:
        async with running_gateway(tmp_path, "stall") as (_gateway, client):
            await client.connect()
            await client.open_session(TOKEN, features=["turn.queue"])
            await client.send_message("first", "op-q-run")
            try:
                await client.send_message("second", "op-q-busy")
            except RpcError as exc:
                assert exc.code == "BUSY"
            else:
                raise AssertionError("省略 mode 时忙会话仍应 BUSY")
            queued = await client.send_message("second", "op-q-2", mode="queue")
            assert queued["status"] == "queued"
            listed = await client.list_queue()
            items = listed["items"]
            assert isinstance(items, list)
            queue_id = queued["queue_id"]
            assert isinstance(queue_id, str)
            await client.cancel_queue_item(queue_id, "op-q-cancel")
            interrupted = await client.send_message("third", "op-q-3", mode="interrupt")
            assert "run_id" in interrupted

    asyncio.run(body())


def test_non_focused_approval_emits_session_status(tmp_path: Path) -> None:
    async def body() -> None:
        async with running_gateway(tmp_path, "reply") as (gateway, focused):
            await focused.connect()
            await focused.open_session(
                TOKEN,
                features=["session.multi", "host.approval"],
            )
            created = await focused.create_session("op-appr-create", title="审批会话")
            other_id = created["session_id"]
            assert isinstance(other_id, str)
            await focused.request("message.list", {"session_id": "sess-1"})
            gateway.manager.store.insert_approval(
                "inv-cross",
                other_id,
                "needs_approval",
                '{"note":"x"}',
            )
            gateway.manager.publish_approval(
                other_id,
                "inv-cross",
                "needs_approval",
                {"note": "x"},
            )
            saw_pending = False
            saw_approval = False
            deadline = asyncio.get_running_loop().time() + 2.0
            while asyncio.get_running_loop().time() < deadline:
                try:
                    event = await focused.next_event(timeout=0.4)
                except RequestTimeoutError:
                    break
                name = event.get("event")
                params = event.get("params")
                if name == "approval.requested":
                    saw_approval = True
                typed_params = cast(JsonObject, params) if isinstance(params, dict) else {}
                if (
                    name == "session.status"
                    and typed_params.get("session_id") == other_id
                    and typed_params.get("status") == "pending_approval"
                ):
                    saw_pending = True
                    break
            assert saw_pending
            assert saw_approval is False
            listed = await focused.list_sessions()
            sessions = listed["sessions"]
            assert isinstance(sessions, list)
            typed_sessions = cast(list[object], sessions)
            found = False
            for item in typed_sessions:
                if not isinstance(item, dict):
                    continue
                typed_item = cast(JsonObject, item)
                if typed_item.get("session_id") == other_id:
                    assert typed_item["status"] == "pending_approval"
                    found = True
            assert found

    asyncio.run(body())
