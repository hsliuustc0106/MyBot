"""note.undo removes an unchanged write and rejects external edits."""

from __future__ import annotations

import asyncio

from testing.chat_c1.errors import RpcError
from testing.chat_c1.tests.p2_support import reference_pair


def test_note_undo_success_and_idempotent_replay() -> None:
    async def body() -> None:
        async with reference_pair(features=["note.undo"]) as (server, client):
            digest = await server.publish_note_written(
                session_id=client.session_id or "sess-1",
                write_id="write-1",
                path="notes/today.md",
                summary="today",
                content="hello note",
            )
            event = await client.next_event(timeout=1.0)
            assert event["event"] == "note.written"
            params = event["params"]
            assert isinstance(params, dict)
            assert params["sha256"] == digest
            undone = await client.undo_note("write-1", "op-undo-1")
            assert undone["status"] == "undone"
            replay = await client.undo_note("write-1", "op-undo-1")
            assert replay == undone

    asyncio.run(body())


def test_note_undo_conflict_after_external_edit() -> None:
    async def body() -> None:
        async with reference_pair(features=["note.undo"]) as (server, client):
            await server.publish_note_written(
                session_id=client.session_id or "sess-1",
                write_id="write-2",
                path="notes/today.md",
                summary="today",
                content="hello note",
            )
            await client.next_event(timeout=1.0)
            server.mutate_note("write-2", "changed outside")
            try:
                await client.undo_note("write-2", "op-undo-2")
            except RpcError as exc:
                assert exc.code == "CONFLICT"
            else:
                raise AssertionError("外部修改后撤回应当冲突")

    asyncio.run(body())
