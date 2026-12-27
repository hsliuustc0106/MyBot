"""tool.progress is delivered only after feature negotiation."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator

from testing.chat_c1.client import ChatC1Client
from testing.chat_c1.contract_support import TOKEN
from testing.chat_c1.errors import RequestTimeoutError
from testing.chat_c1.tests.p2_support import reference_pair

ROOT = Path(__file__).resolve().parents[3]
SCHEMA_PATH = ROOT / "contracts" / "schemas" / "chat-c1.v0.schema.json"


def _tool_progress_validator() -> Any:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert isinstance(schema, dict)
    typed_schema = cast(dict[str, object], schema)
    wrapper: dict[str, object] = {
        "$schema": typed_schema["$schema"],
        "$defs": typed_schema["$defs"],
        "$ref": "#/$defs/ToolProgressEvent",
    }
    validator: Any = Draft202012Validator(wrapper)
    return validator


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
                _tool_progress_validator().validate(event)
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


def test_tool_progress_caps_over_limit_payload() -> None:
    async def body() -> None:
        async with reference_pair(features=["tool.progress"]) as (server, client):
            arguments: dict[str, object] = {f"k{i}": "v" for i in range(17)}
            arguments["nested"] = {"bad": True}
            arguments[""] = "empty-key"
            arguments["x" * 65] = "long-key"
            arguments["long"] = "y" * 300
            await server.publish_tool_progress(
                session_id=client.session_id or "sess-1",
                run_id="run-1",
                invocation_id="inv-cap",
                tool="notes_create",
                status="completed",
                elapsed_ms=3,
                arguments=arguments,
                result_summary="z" * 600,
            )
            event = await client.next_event(timeout=1.0)
            assert event["event"] == "tool.progress"
            _tool_progress_validator().validate(event)
            params = event["params"]
            assert isinstance(params, dict)
            typed_params = cast(dict[str, object], params)
            capped = typed_params["arguments"]
            assert isinstance(capped, dict)
            typed_args = cast(dict[str, object], capped)
            assert len(typed_args) <= 16
            assert "nested" not in typed_args
            assert "" not in typed_args
            assert "x" * 65 not in typed_args
            summary = typed_params["result_summary"]
            assert isinstance(summary, str)
            assert len(summary) == 512

    asyncio.run(body())
