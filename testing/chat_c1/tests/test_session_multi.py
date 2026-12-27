"""session.multi unlocks multi-session methods on one connection."""

from __future__ import annotations

import asyncio

from testing.chat_c1.client import ChatC1Client
from testing.chat_c1.contract_support import TOKEN
from testing.chat_c1.errors import RpcError
from testing.chat_c1.tests.p2_support import reference_pair


def test_session_multi_list_create_rename_delete() -> None:
    async def body() -> None:
        async with reference_pair(features=["session.multi"]) as (_server, client):
            listed = await client.list_sessions()
            sessions = listed["sessions"]
            assert isinstance(sessions, list)
            assert sessions[0]["session_id"] == "sess-1"
            created = await client.create_session("op-create-1", title="笔记")
            session_id = created["session_id"]
            assert isinstance(session_id, str)
            created_event = await client.next_event(timeout=1.0)
            assert created_event["event"] == "session.status"
            renamed = await client.rename_session(session_id, "日记", "op-rename-1")
            assert renamed["title"] == "日记"
            event = await client.next_event(timeout=1.0)
            assert event["event"] == "session.status"
            params = event["params"]
            assert isinstance(params, dict)
            assert params["status"] == "renamed"
            assert params["title"] == "日记"
            await client.send_message("hello", "op-send-2", session_id=session_id)
            while True:
                event = await client.next_event(timeout=2.0)
                if event.get("event") == "reply.terminal":
                    break
            listed_messages = await client.request("message.list", {"session_id": session_id})
            messages = listed_messages["messages"]
            assert isinstance(messages, list)
            assert messages[0]["text"] == "hello"
            deleted = await client.delete_session(session_id, "op-delete-1")
            assert deleted["session_id"] == session_id
            try:
                await client.request("message.list", {"session_id": session_id})
            except RpcError as exc:
                assert exc.code == "NOT_FOUND"
            else:
                raise AssertionError("删除后的会话应当不存在")

    asyncio.run(body())


def test_without_session_multi_other_session_is_not_found() -> None:
    async def body() -> None:
        async with reference_pair(features=["session.multi"]) as (server, featured):
            created = await featured.create_session("op-create-2", title="另一会话")
            other_id = created["session_id"]
            assert isinstance(other_id, str)
            plain = ChatC1Client(server.url, timeout=2.0)
            try:
                await plain.connect()
                await plain.open_session(TOKEN)
                try:
                    await plain.request("message.list", {"session_id": other_id})
                except RpcError as exc:
                    assert exc.code == "NOT_FOUND"
                else:
                    raise AssertionError("未协商 session.multi 时不得访问其他会话")
            finally:
                await plain.close()

    asyncio.run(body())
