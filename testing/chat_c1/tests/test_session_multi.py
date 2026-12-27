"""session.multi unlocks multi-session methods on one connection."""

from __future__ import annotations

import asyncio
from typing import cast

from testing.chat_c1.client import ChatC1Client
from testing.chat_c1.contract_support import TOKEN
from testing.chat_c1.errors import RequestTimeoutError, RpcError
from testing.chat_c1.tests.p2_support import reference_pair

JsonObject = dict[str, object]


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


def test_session_create_rename_delete_replay_and_conflict() -> None:
    async def body() -> None:
        async with reference_pair(features=["session.multi"]) as (_server, client):
            created = await client.create_session("op-idem-create", title="笔记")
            replay = await client.create_session("op-idem-create", title="笔记")
            assert replay == created
            try:
                await client.create_session("op-idem-create", title="另一标题")
            except RpcError as exc:
                assert exc.code == "CONFLICT"
            else:
                raise AssertionError("session.create 冲突应当失败")
            session_id = created["session_id"]
            assert isinstance(session_id, str)
            renamed = await client.rename_session(session_id, "日记", "op-idem-rename")
            renamed_replay = await client.rename_session(session_id, "日记", "op-idem-rename")
            assert renamed_replay == renamed
            try:
                await client.rename_session(session_id, "别的", "op-idem-rename")
            except RpcError as exc:
                assert exc.code == "CONFLICT"
            else:
                raise AssertionError("session.rename 冲突应当失败")
            deleted = await client.delete_session(session_id, "op-idem-delete")
            deleted_replay = await client.delete_session(session_id, "op-idem-delete")
            assert deleted_replay == deleted
            try:
                await client.delete_session("sess-1", "op-idem-delete")
            except RpcError as exc:
                assert exc.code == "CONFLICT"
            else:
                raise AssertionError("session.delete 冲突应当失败")

    asyncio.run(body())


def test_failed_method_does_not_switch_focus() -> None:
    async def body() -> None:
        async with reference_pair(features=["session.multi"]) as (server, focused):
            created = await focused.create_session("op-fail-focus", title="另一会话")
            other_id = created["session_id"]
            assert isinstance(other_id, str)
            await focused.request("message.list", {"session_id": "sess-1"})
            try:
                await focused.request("message.send", {"session_id": other_id})
            except RpcError as exc:
                assert exc.code == "INVALID"
            else:
                raise AssertionError("缺 text 的 message.send 应当失败")
            other = ChatC1Client(server.url, timeout=2.0)
            try:
                await other.connect()
                await other.open_session(TOKEN, features=["session.multi"], session_id=other_id)
                server.pause_streams()
                await other.send_message("hello", "op-fail-focus-run", session_id=other_id)
                saw_status = False
                deadline = asyncio.get_running_loop().time() + 2.0
                while asyncio.get_running_loop().time() < deadline:
                    event = await focused.next_event(timeout=1.0)
                    name = event.get("event")
                    params = event.get("params")
                    assert isinstance(params, dict)
                    typed_params = cast(JsonObject, params)
                    if name != "session.status":
                        raise AssertionError(f"失败方法后焦点泄漏 {name}")
                    if typed_params.get("session_id") == other_id:
                        saw_status = True
                        if typed_params.get("status") == "running":
                            break
                assert saw_status
                server.resume_streams()
                other_terminal = None
                while other_terminal is None:
                    event = await other.next_event(timeout=2.0)
                    if event.get("event") == "reply.terminal":
                        other_terminal = event
                leaked = None
                try:
                    leaked = await focused.next_event(timeout=0.3)
                except RequestTimeoutError:
                    leaked = None
                if leaked is not None:
                    assert leaked.get("event") == "session.status"
            finally:
                server.resume_streams()
                await other.close()

    asyncio.run(body())


def test_session_multi_cross_session_gets_status_only() -> None:
    async def body() -> None:
        async with reference_pair(features=["session.multi"]) as (server, focused):
            created = await focused.create_session("op-focus-create", title="另一会话")
            other_id = created["session_id"]
            assert isinstance(other_id, str)
            await focused.request("message.list", {"session_id": "sess-1"})
            other = ChatC1Client(server.url, timeout=2.0)
            try:
                await other.connect()
                await other.open_session(TOKEN, features=["session.multi"], session_id=other_id)
                server.pause_streams()
                await other.send_message("hello", "op-other-run", session_id=other_id)
                saw_status = False
                deadline = asyncio.get_running_loop().time() + 2.0
                while asyncio.get_running_loop().time() < deadline:
                    event = await focused.next_event(timeout=1.0)
                    name = event.get("event")
                    params = event.get("params")
                    assert isinstance(params, dict)
                    typed_params = cast(JsonObject, params)
                    if name in {"run.started", "message.delta", "reply.terminal", "state.changed"}:
                        raise AssertionError(f"跨会话不应收到 {name}")
                    if name == "session.status" and typed_params.get("session_id") == other_id:
                        saw_status = True
                        if typed_params.get("status") == "running":
                            break
                assert saw_status
                server.resume_streams()
                other_terminal = None
                while other_terminal is None:
                    event = await other.next_event(timeout=2.0)
                    if event.get("event") == "reply.terminal":
                        other_terminal = event
                leaked = None
                try:
                    leaked = await focused.next_event(timeout=0.3)
                except RequestTimeoutError:
                    leaked = None
                if leaked is not None:
                    assert leaked.get("event") == "session.status"
            finally:
                server.resume_streams()
                await other.close()

    asyncio.run(body())


def test_legacy_client_sees_not_found_after_bound_session_deleted() -> None:
    async def body() -> None:
        async with reference_pair(features=["session.multi"]) as (server, featured):
            plain = ChatC1Client(server.url, timeout=2.0)
            try:
                await plain.connect()
                await plain.open_session(TOKEN)
                assert plain.session_id == "sess-1"
                await featured.delete_session("sess-1", "op-delete-bound")
                try:
                    await plain.request("message.list", {"session_id": "sess-1"})
                except RpcError as exc:
                    assert exc.code == "NOT_FOUND"
                else:
                    raise AssertionError("绑定会话删除后旧客户端应当 NOT_FOUND")
            finally:
                await plain.close()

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
