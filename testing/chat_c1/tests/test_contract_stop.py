"""CHAT-C1 contract case: stop a reply while deltas are still streaming."""

from __future__ import annotations

import asyncio
from typing import cast

from testing.chat_c1.contract_support import contract_target, opened_client


def test_contract_stop_mid_stream() -> None:
    async def body() -> None:
        async with contract_target("stall") as (url, _server):
            client = await opened_client(url)
            try:
                sent = await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-stop",
                        "text": "hello",
                    },
                )
                first = await client.next_event()
                assert first["event"] in {"run.started", "message.delta", "state.changed"}
                stopped = await client.request(
                    "reply.stop",
                    {"session_id": client.session_id, "run_id": sent["run_id"]},
                )
                assert stopped["status"] == "cancelled"
                terminal = None
                for _ in range(8):
                    event = await client.next_event()
                    if event.get("event") == "reply.terminal":
                        terminal = event
                        break
                assert terminal is not None
                raw_params = terminal["params"]
                assert isinstance(raw_params, dict)
                params = cast(dict[str, object], raw_params)
                assert params["status"] == "cancelled"
                message = params["message"]
                assert isinstance(message, dict)
                typed_message = cast(dict[str, object], message)
                assert "text" not in typed_message
            finally:
                await client.close()

    asyncio.run(body())
