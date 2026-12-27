"""tool.progress is delivered only after feature negotiation."""

from __future__ import annotations

import asyncio

from testing.chat_c1.client import ChatC1Client
from testing.chat_c1.contract_support import TOKEN
from testing.chat_c1.errors import RequestTimeoutError
from testing.chat_c1.tests.p2_support import reference_pair


def test_tool_progress_requires_feature() -> None:
    async def body() -> None:
        async with reference_pair(features=["tool.progress"]) as (server, featured):
            plain = ChatC1Client(server.url, timeout=2.0)
            try:
                await plain.connect()
                await plain.open_session(TOKEN)
                await server.publish_tool_progress(
                    session_id=featured.session_id or "sess-1",
                    run_id="run-1",
                    invocation_id="inv-1",
                    tool="notes_create",
                    status="completed",
                    elapsed_ms=12,
                    arguments={"path": "notes/today.md"},
                    result_summary="wrote notes/today.md",
                )
                event = await featured.next_event(timeout=1.0)
                assert event["event"] == "tool.progress"
                params = event["params"]
                assert isinstance(params, dict)
                assert params["tool"] == "notes_create"
                assert params["result_summary"] == "wrote notes/today.md"
                try:
                    leaked = await plain.next_event(timeout=0.3)
                except RequestTimeoutError:
                    leaked = None
                assert leaked is None
            finally:
                await plain.close()

    asyncio.run(body())
