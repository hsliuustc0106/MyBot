"""P2-3 notes create, undo, approval, and document reads on the production stack."""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from typing import cast

import pytest

from runtime.api import RuntimeConfig, assemble
from testing.chat_c1.client import ChatC1Client
from testing.chat_c1.contract_support import TOKEN
from testing.chat_c1.errors import RpcError
from testing.fakes.llm_mock import LlmMock

pytestmark = pytest.mark.usefixtures("patched_dsh_runtime")

CREATE_TOOL = "mcp__host__notes_create"
DELETE_TOOL = "mcp__host__notes_delete"
UPDATE_TOOL = "mcp__host__notes_update"
READ_TOOL = "mcp__host__doc_read_pages"


def _write_pdf(path: Path, text: str) -> None:
    content = f"BT /F1 12 Tf 10 100 Td ({text}) Tj ET\n"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] "
            "/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>"
        ),
        f"<< /Length {len(content)} >>\nstream\n{content}endstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    pieces = ["%PDF-1.1\n"]
    offsets = [0]
    position = len(pieces[0])
    for index, body in enumerate(objects, start=1):
        offsets.append(position)
        chunk = f"{index} 0 obj\n{body}\nendobj\n"
        pieces.append(chunk)
        position += len(chunk)
    xref_at = position
    xref = ["xref\n", f"0 {len(objects) + 1}\n", "0000000000 65535 f \n"]
    for offset in offsets[1:]:
        xref.append(f"{offset:010d} 00000 n \n")
    trailer = f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n"
    path.write_bytes("".join(pieces + xref + [trailer]).encode("latin-1"))


def _as_dict(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    typed = cast(dict[object, object], value)
    result: dict[str, object] = {}
    for key, item in typed.items():
        if isinstance(key, str):
            result[key] = item
    return result


async def _open(url: str) -> ChatC1Client:
    client = ChatC1Client(url, timeout=20.0)
    await client.connect()
    await client.open_session(TOKEN, features=["host.approval", "note.undo"])
    return client


async def _wait_event(client: ChatC1Client, name: str, timeout: float = 20.0) -> dict[str, object]:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        remaining = max(0.1, deadline - asyncio.get_running_loop().time())
        event = await client.next_event(timeout=remaining)
        if event.get("event") == name:
            params = event.get("params")
            typed = _as_dict(params)
            return {} if typed is None else typed
    raise TimeoutError(name)


async def _wait_terminal(client: ChatC1Client, timeout: float = 20.0) -> dict[str, object]:
    return await _wait_event(client, "reply.terminal", timeout=timeout)


async def _wait_idle(client: ChatC1Client, timeout: float = 20.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        snapshot = await client.request("state.sync", {"session_id": client.session_id})
        if snapshot.get("state") == "idle":
            return
        await asyncio.sleep(0.05)
    raise TimeoutError("idle")


def test_notes_create_emits_receipt_and_undo_removes_file(llm_mock: LlmMock) -> None:
    async def body() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assembled = assemble(
                RuntimeConfig(
                    db_path=root / "control.sqlite",
                    token=TOKEN,
                    harness="dsh",
                    dsh_home=root / "dsh-home",
                    workspace=root / "workspace",
                    llm_base_url=llm_mock.base_url,
                )
            )
            url = await assembled.start()
            llm_mock.enqueue(
                "tool_call",
                calls=[
                    {
                        "id": "call_create",
                        "name": CREATE_TOOL,
                        "input": {"path": "today.md", "content": "hello note"},
                    }
                ],
            )
            llm_mock.enqueue("success", text="created")
            client = await _open(url)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-create",
                        "text": "write a note",
                    },
                )
                written = await _wait_event(client, "note.written")
                await _wait_terminal(client)
                write_id = written.get("write_id")
                assert isinstance(write_id, str)
                assert written.get("path") == "notes/today.md"
                assert (root / "notes" / "today.md").read_text(encoding="utf-8") == "hello note"
                undone = await client.undo_note(write_id, "op-undo-create")
                assert undone["status"] == "undone"
                replay = await client.undo_note(write_id, "op-undo-create")
                assert replay == undone
                assert not (root / "notes" / "today.md").exists()
            finally:
                await client.close()
                await assembled.stop()

    asyncio.run(body())


def test_notes_undo_conflict_after_external_edit(llm_mock: LlmMock) -> None:
    async def body() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assembled = assemble(
                RuntimeConfig(
                    db_path=root / "control.sqlite",
                    token=TOKEN,
                    harness="dsh",
                    dsh_home=root / "dsh-home",
                    workspace=root / "workspace",
                    llm_base_url=llm_mock.base_url,
                )
            )
            url = await assembled.start()
            llm_mock.enqueue(
                "tool_call",
                calls=[
                    {
                        "id": "call_create",
                        "name": CREATE_TOOL,
                        "input": {"path": "today.md", "content": "hello note"},
                    }
                ],
            )
            llm_mock.enqueue("success", text="created")
            client = await _open(url)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-create-conflict",
                        "text": "write a note",
                    },
                )
                written = await _wait_event(client, "note.written")
                await _wait_terminal(client)
                write_id = written.get("write_id")
                assert isinstance(write_id, str)
                (root / "notes" / "today.md").write_text("changed outside", encoding="utf-8")
                try:
                    await client.undo_note(write_id, "op-undo-conflict")
                except RpcError as exc:
                    assert exc.code == "CONFLICT"
                else:
                    raise AssertionError("外部修改后撤回应当冲突")
                current = (root / "notes" / "today.md").read_text(encoding="utf-8")
                assert current == "changed outside"
            finally:
                await client.close()
                await assembled.stop()

    asyncio.run(body())


def test_notes_delete_requires_approval(llm_mock: LlmMock) -> None:
    async def body() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assembled = assemble(
                RuntimeConfig(
                    db_path=root / "control.sqlite",
                    token=TOKEN,
                    harness="dsh",
                    dsh_home=root / "dsh-home",
                    workspace=root / "workspace",
                    llm_base_url=llm_mock.base_url,
                )
            )
            url = await assembled.start()
            notes = root / "notes"
            notes.mkdir(parents=True, exist_ok=True)
            (notes / "today.md").write_text("keep me", encoding="utf-8")
            llm_mock.enqueue(
                "tool_call",
                calls=[
                    {
                        "id": "call_delete",
                        "name": DELETE_TOOL,
                        "input": {"path": "today.md"},
                    }
                ],
            )
            llm_mock.enqueue("success", text="pending-delete")
            client = await _open(url)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-delete",
                        "text": "delete the note",
                    },
                )
                requested = await _wait_event(client, "approval.requested")
                await _wait_terminal(client)
                await _wait_idle(client)
                invocation_id = requested.get("invocation_id")
                assert isinstance(invocation_id, str)
                assert (notes / "today.md").read_text(encoding="utf-8") == "keep me"
                denied = await client.request(
                    "approval.resolve",
                    {
                        "session_id": client.session_id,
                        "invocation_id": invocation_id,
                        "decision": "deny",
                        "operation_id": "op-deny-delete",
                    },
                )
                assert denied["decision"] == "deny"
                await _wait_terminal(client)
                assert (notes / "today.md").read_text(encoding="utf-8") == "keep me"
            finally:
                await client.close()
                await assembled.stop()

        llm_mock.requests.clear()
        llm_mock.clear_scripts()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assembled = assemble(
                RuntimeConfig(
                    db_path=root / "control.sqlite",
                    token=TOKEN,
                    harness="dsh",
                    dsh_home=root / "dsh-home",
                    workspace=root / "workspace",
                    llm_base_url=llm_mock.base_url,
                )
            )
            url = await assembled.start()
            notes = root / "notes"
            notes.mkdir(parents=True, exist_ok=True)
            (notes / "today.md").write_text("remove me", encoding="utf-8")
            llm_mock.enqueue(
                "tool_call",
                calls=[
                    {
                        "id": "call_delete",
                        "name": DELETE_TOOL,
                        "input": {"path": "today.md"},
                    }
                ],
            )
            llm_mock.enqueue("success", text="pending-delete")
            llm_mock.enqueue("success", text="deleted-ack")
            client = await _open(url)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-delete-approve",
                        "text": "delete the note",
                    },
                )
                requested = await _wait_event(client, "approval.requested")
                await _wait_terminal(client)
                await _wait_idle(client)
                invocation_id = requested.get("invocation_id")
                assert isinstance(invocation_id, str)
                approved = await client.request(
                    "approval.resolve",
                    {
                        "session_id": client.session_id,
                        "invocation_id": invocation_id,
                        "decision": "approve",
                        "operation_id": "op-approve-delete",
                    },
                )
                assert approved["decision"] == "approve"
                await _wait_terminal(client)
                assert not (notes / "today.md").exists()
            finally:
                await client.close()
                await assembled.stop()

    asyncio.run(body())


def test_notes_update_deny_leaves_disk_unchanged(llm_mock: LlmMock) -> None:
    async def body() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assembled = assemble(
                RuntimeConfig(
                    db_path=root / "control.sqlite",
                    token=TOKEN,
                    harness="dsh",
                    dsh_home=root / "dsh-home",
                    workspace=root / "workspace",
                    llm_base_url=llm_mock.base_url,
                )
            )
            url = await assembled.start()
            notes = root / "notes"
            notes.mkdir(parents=True, exist_ok=True)
            (notes / "today.md").write_text("original", encoding="utf-8")
            llm_mock.enqueue(
                "tool_call",
                calls=[
                    {
                        "id": "call_update",
                        "name": UPDATE_TOOL,
                        "input": {"path": "today.md", "content": "changed"},
                    }
                ],
            )
            llm_mock.enqueue("success", text="pending-update")
            client = await _open(url)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-update",
                        "text": "update the note",
                    },
                )
                requested = await _wait_event(client, "approval.requested")
                await _wait_terminal(client)
                await _wait_idle(client)
                invocation_id = requested.get("invocation_id")
                assert isinstance(invocation_id, str)
                await client.request(
                    "approval.resolve",
                    {
                        "session_id": client.session_id,
                        "invocation_id": invocation_id,
                        "decision": "deny",
                        "operation_id": "op-deny-update",
                    },
                )
                await _wait_terminal(client)
                assert (notes / "today.md").read_text(encoding="utf-8") == "original"
            finally:
                await client.close()
                await assembled.stop()

    asyncio.run(body())


def test_notes_update_approve_writes_and_snapshots(llm_mock: LlmMock) -> None:
    async def body() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assembled = assemble(
                RuntimeConfig(
                    db_path=root / "control.sqlite",
                    token=TOKEN,
                    harness="dsh",
                    dsh_home=root / "dsh-home",
                    workspace=root / "workspace",
                    llm_base_url=llm_mock.base_url,
                )
            )
            url = await assembled.start()
            notes = root / "notes"
            notes.mkdir(parents=True, exist_ok=True)
            (notes / "today.md").write_text("original", encoding="utf-8")
            llm_mock.enqueue(
                "tool_call",
                calls=[
                    {
                        "id": "call_update",
                        "name": UPDATE_TOOL,
                        "input": {"path": "today.md", "content": "changed"},
                    }
                ],
            )
            llm_mock.enqueue("success", text="pending-update")
            llm_mock.enqueue("success", text="updated-ack")
            client = await _open(url)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-update-approve",
                        "text": "update the note",
                    },
                )
                requested = await _wait_event(client, "approval.requested")
                await _wait_terminal(client)
                await _wait_idle(client)
                invocation_id = requested.get("invocation_id")
                assert isinstance(invocation_id, str)
                assert (notes / "today.md").read_text(encoding="utf-8") == "original"
                approved = await client.request(
                    "approval.resolve",
                    {
                        "session_id": client.session_id,
                        "invocation_id": invocation_id,
                        "decision": "approve",
                        "operation_id": "op-approve-update",
                    },
                )
                assert approved["decision"] == "approve"
                await _wait_terminal(client)
                assert (notes / "today.md").read_text(encoding="utf-8") == "changed"
                snapshots = list((root / "note-snapshots").glob("*.md"))
                assert snapshots
                assert any(path.read_text(encoding="utf-8") == "original" for path in snapshots)
            finally:
                await client.close()
                await assembled.stop()

    asyncio.run(body())


def test_notes_update_cancel_or_clear_leaves_no_side_effects(llm_mock: LlmMock) -> None:
    async def body() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assembled = assemble(
                RuntimeConfig(
                    db_path=root / "control.sqlite",
                    token=TOKEN,
                    harness="dsh",
                    dsh_home=root / "dsh-home",
                    workspace=root / "workspace",
                    llm_base_url=llm_mock.base_url,
                )
            )
            url = await assembled.start()
            notes = root / "notes"
            notes.mkdir(parents=True, exist_ok=True)
            (notes / "today.md").write_text("original", encoding="utf-8")
            llm_mock.enqueue(
                "tool_call",
                calls=[
                    {
                        "id": "call_update",
                        "name": UPDATE_TOOL,
                        "input": {"path": "today.md", "content": "changed"},
                    }
                ],
            )
            llm_mock.enqueue("stall", after_stall="success", text="stopped")
            client = await _open(url)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-update-cancel",
                        "text": "update the note",
                    },
                )
                requested = await _wait_event(client, "approval.requested")
                invocation_id = requested.get("invocation_id")
                assert isinstance(invocation_id, str)
                llm_mock.wait_for_request(2, timeout_s=15.0)
                stopped = await client.request("reply.stop", {"session_id": client.session_id})
                assert stopped["status"] == "cancelled"
                llm_mock.release_stall()
                await _wait_terminal(client)
                with pytest.raises(RpcError) as exc:
                    await client.request(
                        "approval.resolve",
                        {
                            "session_id": client.session_id,
                            "invocation_id": invocation_id,
                            "decision": "approve",
                            "operation_id": "op-late-update-cancel",
                        },
                    )
                assert exc.value.code in {"INVALID", "NOT_FOUND"}
                assert (notes / "today.md").read_text(encoding="utf-8") == "original"
                snapshots = list((root / "note-snapshots").glob("*.md"))
                assert snapshots == []
            finally:
                await client.close()
                await assembled.stop()

        llm_mock.requests.clear()
        llm_mock.clear_scripts()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assembled = assemble(
                RuntimeConfig(
                    db_path=root / "control.sqlite",
                    token=TOKEN,
                    harness="dsh",
                    dsh_home=root / "dsh-home",
                    workspace=root / "workspace",
                    llm_base_url=llm_mock.base_url,
                )
            )
            url = await assembled.start()
            notes = root / "notes"
            notes.mkdir(parents=True, exist_ok=True)
            (notes / "today.md").write_text("original", encoding="utf-8")
            llm_mock.enqueue(
                "tool_call",
                calls=[
                    {
                        "id": "call_update",
                        "name": UPDATE_TOOL,
                        "input": {"path": "today.md", "content": "changed"},
                    }
                ],
            )
            llm_mock.enqueue("success", text="pending-update")
            client = await _open(url)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-update-clear",
                        "text": "update the note",
                    },
                )
                requested = await _wait_event(client, "approval.requested")
                invocation_id = requested.get("invocation_id")
                assert isinstance(invocation_id, str)
                await _wait_terminal(client)
                await client.request("history.clear", {"session_id": client.session_id})
                with pytest.raises(RpcError) as exc:
                    await client.request(
                        "approval.resolve",
                        {
                            "session_id": client.session_id,
                            "invocation_id": invocation_id,
                            "decision": "approve",
                            "operation_id": "op-late-update-clear",
                        },
                    )
                assert exc.value.code in {"INVALID", "NOT_FOUND"}
                assert (notes / "today.md").read_text(encoding="utf-8") == "original"
                snapshots = list((root / "note-snapshots").glob("*.md"))
                assert snapshots == []
            finally:
                await client.close()
                await assembled.stop()

    asyncio.run(body())


def test_doc_read_pages_pdf_via_host_tool(llm_mock: LlmMock) -> None:
    async def body() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assembled = assemble(
                RuntimeConfig(
                    db_path=root / "control.sqlite",
                    token=TOKEN,
                    harness="dsh",
                    dsh_home=root / "dsh-home",
                    workspace=root / "workspace",
                    llm_base_url=llm_mock.base_url,
                )
            )
            url = await assembled.start()
            docs = root / "docs"
            docs.mkdir(parents=True, exist_ok=True)
            _write_pdf(docs / "sample.pdf", "HelloPDF")
            llm_mock.enqueue(
                "tool_call",
                calls=[
                    {
                        "id": "call_pdf",
                        "name": READ_TOOL,
                        "input": {"path": "sample.pdf", "start": 1, "end": 1},
                    }
                ],
            )
            llm_mock.enqueue("success", text="pdf-ack")
            client = await _open(url)
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-pdf",
                        "text": "read the pdf",
                    },
                )
                await _wait_terminal(client)
                follow = llm_mock.requests[-1]
                blob = json.dumps(follow)
                assert "HelloPDF" in blob
            finally:
                await client.close()
                await assembled.stop()

    asyncio.run(body())
