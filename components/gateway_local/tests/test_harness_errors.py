from __future__ import annotations

import asyncio
from pathlib import Path

from testing.chat_c1.client import ChatC1Client
from testing.chat_c1.errors import RpcError
from testing.fakes.harness_fake import FakeHarness

from control_store.api import ControlStore
from gateway_local.api import GatewayLocal
from harness.api import HarnessSessionOwned, HarnessUnavailable
from session_manager.api import SessionManager

TOKEN = "local-dev-token"


class _FlipHarness(FakeHarness):
    def __init__(self) -> None:
        super().__init__("reply", reply_text="hello from fake")
        self.fail_resume: Exception | None = None
        self.fail_open = False
        self._opens = 0

    def open_session(self, session_id: str) -> str:
        self._opens += 1
        if self.fail_open and self._opens > 1:
            raise HarnessUnavailable("open failed")
        return super().open_session(session_id)

    def resume_session(self, session_id: str, binding_id: str) -> None:
        if self.fail_resume is not None:
            raise self.fail_resume
        super().resume_session(session_id, binding_id)


def _drop_opened(manager: SessionManager) -> None:
    opened = object.__getattribute__(manager, "_opened_sessions")
    if isinstance(opened, set):
        opened.clear()


def test_send_owned_returns_conflict_and_unblocks(tmp_path: Path) -> None:
    async def body() -> None:
        store = ControlStore(tmp_path / "control.sqlite")
        harness = _FlipHarness()
        manager = SessionManager(store, harness)
        gateway = GatewayLocal(manager, token=TOKEN)
        url = await gateway.start()
        client = ChatC1Client(url, timeout=2.0)
        try:
            await client.connect()
            await client.open_session(TOKEN)
            binding = store.get_harness_binding("sess-1")
            assert binding is not None and binding.binding_id
            _drop_opened(manager)
            harness.fail_resume = HarnessSessionOwned()
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-owned",
                        "text": "hello",
                    },
                )
            except RpcError as exc:
                assert exc.code == "CONFLICT"
            else:
                raise AssertionError("expected CONFLICT")
            run = store.get_run("run-op-owned")
            assert run.status == "failed"
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-owned",
                        "text": "hello",
                    },
                )
            except RpcError as exc:
                assert exc.code == "CONFLICT"
            else:
                raise AssertionError("expected replayed CONFLICT")
            harness.fail_resume = None
            result = await client.request(
                "message.send",
                {
                    "session_id": client.session_id,
                    "operation_id": "op-after-owned",
                    "text": "again",
                },
            )
            assert result["operation_id"] == "op-after-owned"
            event = await client.next_event(timeout=2.0)
            while event.get("event") != "reply.terminal":
                event = await client.next_event(timeout=2.0)
        finally:
            await client.close()
            await gateway.stop()
            store.close()

    asyncio.run(body())


def test_send_unavailable_returns_unavailable_and_unblocks(tmp_path: Path) -> None:
    async def body() -> None:
        store = ControlStore(tmp_path / "control.sqlite")
        harness = _FlipHarness()
        manager = SessionManager(store, harness)
        gateway = GatewayLocal(manager, token=TOKEN)
        url = await gateway.start()
        client = ChatC1Client(url, timeout=2.0)
        try:
            await client.connect()
            await client.open_session(TOKEN)
            binding = store.get_harness_binding("sess-1")
            assert binding is not None and binding.binding_id
            _drop_opened(manager)
            harness.fail_resume = HarnessUnavailable("temporary harness fault")
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-unavail",
                        "text": "hello",
                    },
                )
            except RpcError as exc:
                assert exc.code == "UNAVAILABLE"
            else:
                raise AssertionError("expected UNAVAILABLE")
            run = store.get_run("run-op-unavail")
            assert run.status == "failed"
            try:
                await client.request(
                    "message.send",
                    {
                        "session_id": client.session_id,
                        "operation_id": "op-unavail",
                        "text": "hello",
                    },
                )
            except RpcError as exc:
                assert exc.code == "UNAVAILABLE"
            else:
                raise AssertionError("expected replayed UNAVAILABLE")
            harness.fail_resume = None
            result = await client.request(
                "message.send",
                {
                    "session_id": client.session_id,
                    "operation_id": "op-after-unavail",
                    "text": "again",
                },
            )
            assert result["operation_id"] == "op-after-unavail"
        finally:
            await client.close()
            await gateway.stop()
            store.close()

    asyncio.run(body())


def test_history_clear_open_failure_keeps_history(tmp_path: Path) -> None:
    async def body() -> None:
        store = ControlStore(tmp_path / "control.sqlite")
        harness = _FlipHarness()
        manager = SessionManager(store, harness)
        gateway = GatewayLocal(manager, token=TOKEN)
        url = await gateway.start()
        client = ChatC1Client(url, timeout=2.0)
        try:
            await client.connect()
            await client.open_session(TOKEN)
            await client.request(
                "message.send",
                {
                    "session_id": client.session_id,
                    "operation_id": "op-before-clear",
                    "text": "hello",
                },
            )
            event = await client.next_event(timeout=2.0)
            while event.get("event") != "reply.terminal":
                event = await client.next_event(timeout=2.0)
            listed = await client.request("message.list", {"session_id": client.session_id})
            before = listed["messages"]
            assert isinstance(before, list) and before
            harness.fail_open = True
            try:
                await client.request(
                    "history.clear",
                    {"session_id": client.session_id, "operation_id": "op-clear-fail"},
                )
            except RpcError as exc:
                assert exc.code == "UNAVAILABLE"
            else:
                raise AssertionError("expected UNAVAILABLE")
            again = await client.request("message.list", {"session_id": client.session_id})
            assert again["messages"] == before
        finally:
            await client.close()
            await gateway.stop()
            store.close()

    asyncio.run(body())
