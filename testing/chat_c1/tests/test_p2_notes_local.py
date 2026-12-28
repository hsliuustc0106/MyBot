"""Production Gateway note.undo against Host notes without DSH."""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path

from runtime.api import RuntimeConfig, assemble
from testing.chat_c1.client import ChatC1Client
from testing.chat_c1.contract_support import TOKEN
from testing.chat_c1.errors import RpcError


def test_gateway_note_undo_and_feature_gate() -> None:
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
            featured = ChatC1Client(url, timeout=5.0)
            plain = ChatC1Client(url, timeout=5.0)
            try:
                assert assembled.host_mcp is not None
                created = assembled.host_mcp.api.execute(
                    "notes_create",
                    {"path": "today.md", "content": "hello note"},
                    test_tools=False,
                    session_id="sess-1",
                )
                payload = json.loads(created)
                write_id = payload.get("write_id")
                assert isinstance(write_id, str)
                write = assembled.host_mcp.api.take_note_write(write_id)
                assert write is not None
                await featured.connect()
                await featured.open_session(TOKEN, features=["note.undo"])
                assembled.manager.publish_note_written(write)
                event = await featured.next_event(timeout=2.0)
                assert event.get("event") == "note.written"
                undone = await featured.undo_note(write.write_id, "op-local-undo")
                assert undone["status"] == "undone"
                await plain.connect()
                await plain.open_session(TOKEN)
                try:
                    await plain.undo_note(write.write_id, "op-plain")
                except RpcError as exc:
                    assert exc.code == "INVALID"
                else:
                    raise AssertionError("未协商 note.undo 应当拒绝")
            finally:
                await featured.close()
                await plain.close()
                await assembled.stop()

    asyncio.run(body())
