"""CHAT-C1 contract case: SIGKILL the gateway and recover the run as unknown."""

from __future__ import annotations

import asyncio
import contextlib
import tempfile
from pathlib import Path
from typing import cast

from testing.chat_c1.client import ChatC1Client
from testing.chat_c1.contract_support import TOKEN, kill_gateway, spawn_gateway
from testing.chat_c1.errors import DisconnectedError, RequestTimeoutError


def test_contract_server_killed_unknown() -> None:
    async def body() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "control.sqlite"
            proc, url = spawn_gateway(db_path, script="stall")
            client = ChatC1Client(url, timeout=2.0)
            try:
                await client.connect()
                await client.open_session(TOKEN)
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-kill",
                        "text": "hello",
                    },
                )
                session_id = client.session_id
                port = int(url.rsplit(":", maxsplit=1)[1])
                kill_gateway(proc)
                with contextlib.suppress(DisconnectedError, RequestTimeoutError):
                    await client.next_event(timeout=0.5)
                restarted, restarted_url = spawn_gateway(db_path, port=port, script="reply")
                try:
                    await client.reconnect()
                    # reconnect uses the original URL stored on the client
                    del restarted_url
                    await client.open_session(TOKEN, session_id=session_id)
                    operation = await client.request(
                        "operation.get",
                        {"session_id": session_id, "operation_id": "op-kill"},
                    )
                    assert operation["status"] == "unknown"
                    listed = await client.request("message.list", {"session_id": session_id})
                    raw_messages = listed["messages"]
                    assert isinstance(raw_messages, list)
                    messages = cast(list[object], raw_messages)
                    user = messages[0]
                    assert isinstance(user, dict)
                    typed_user = cast(dict[str, object], user)
                    assert typed_user["role"] == "user"
                    assert typed_user["status"] == "delivered"
                    assert typed_user["text"] == "hello"
                    assistant = messages[-1]
                    assert isinstance(assistant, dict)
                    typed_assistant = cast(dict[str, object], assistant)
                    assert typed_assistant["status"] == "unknown"
                    assert "text" not in typed_assistant
                    replay = await client.request(
                        "message.send",
                        {
                            "session_id": session_id,
                            "operation_id": "op-kill",
                            "text": "hello",
                        },
                    )
                    assert replay["run_id"] == operation.get("run_id")
                    listed_again = await client.request(
                        "message.list",
                        {"session_id": session_id},
                    )
                    raw_again = listed_again["messages"]
                    assert isinstance(raw_again, list)
                    again = cast(list[object], raw_again)
                    assert len(again) == len(messages)
                finally:
                    if restarted.poll() is None:
                        restarted.terminate()
                        restarted.wait(timeout=5)
            finally:
                await client.close()
                if proc.poll() is None:
                    kill_gateway(proc)

    asyncio.run(body())
