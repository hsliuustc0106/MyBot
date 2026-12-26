"""Runtime selects a harness from config and recovers before opening Gateway."""

from __future__ import annotations

import asyncio
from pathlib import Path

from testing.fakes.harness_fake import FakeHarness

from control_store.api import ControlStore
from runtime.api import RuntimeConfig, assemble


def test_assemble_defaults_to_selecting_configured_fake(tmp_path: Path) -> None:
    assembled = assemble(
        RuntimeConfig(
            db_path=tmp_path / "control.sqlite",
            token="local-dev-token",
            harness="fake",
            fake_script="reply",
        )
    )
    try:
        assert isinstance(assembled.harness, FakeHarness)
        assert assembled.gateway.url == ""
    finally:
        assembled.store.close()


def test_startup_recovers_unknown_before_gateway_opens(tmp_path: Path) -> None:
    db_path = tmp_path / "control.sqlite"
    seed = ControlStore(db_path)
    accepted = seed.accept_send("sess-1", "op-recover", "hello")
    seed.mark_running(accepted.run_id)
    seed.close()

    assembled = assemble(
        RuntimeConfig(
            db_path=db_path,
            token="local-dev-token",
            harness="fake",
        )
    )

    async def body() -> None:
        try:
            url = await assembled.start()
            assert url.startswith("ws://127.0.0.1:")
            assert assembled.recovered is not None
            assert accepted.run_id in assembled.recovered.unknown_run_ids
            run = assembled.store.get_run(accepted.run_id)
            assert run.status == "unknown"
        finally:
            await assembled.stop()

    asyncio.run(body())
