"""approval.requested is delivered only to clients that negotiated host.approval."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from host_mcp.api import ApprovalRequest
from runtime.api import RuntimeConfig, assemble
from testing.chat_c1.client import ChatC1Client
from testing.chat_c1.contract_support import TOKEN
from testing.chat_c1.errors import RequestTimeoutError


def test_approval_requested_requires_host_approval_feature() -> None:
    async def body() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assembled = assemble(
                RuntimeConfig(
                    db_path=root / "control.sqlite",
                    token=TOKEN,
                    harness="fake",
                )
            )
            url = await assembled.start()
            plain = ChatC1Client(url, timeout=2.0)
            featured = ChatC1Client(url, timeout=2.0)
            try:
                await plain.connect()
                await plain.open_session(TOKEN)
                await featured.connect()
                await featured.open_session(TOKEN, features=["host.approval"])
                assembled.manager.publish_approval_requested(
                    ApprovalRequest(
                        session_id=plain.session_id or "sess-1",
                        invocation_id="inv-feature",
                        tool="needs_approval",
                        arguments={"note": "x"},
                    )
                )
                event = await featured.next_event(timeout=2.0)
                assert event.get("event") == "approval.requested"
                try:
                    leaked = await plain.next_event(timeout=0.4)
                except RequestTimeoutError:
                    leaked = None
                assert leaked is None
            finally:
                await plain.close()
                await featured.close()
                await assembled.stop()

    asyncio.run(body())
