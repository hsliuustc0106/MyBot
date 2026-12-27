"""Validate CHAT-C1 examples and generated type consistency."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from tools.contracts.generate import check_generated

ROOT = Path(__file__).resolve().parents[3]
SCHEMA_PATH = ROOT / "contracts" / "schemas" / "chat-c1.v0.schema.json"
EXAMPLES = ROOT / "contracts" / "examples"
INDEX_PATH = EXAMPLES / "index.json"


def _schema() -> dict[str, object]:
    payload = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return cast(dict[str, object], payload)


def _index() -> dict[str, object]:
    payload = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return cast(dict[str, object], payload)


def _validator_for(schema: dict[str, object], ref: str) -> Any:
    wrapper: dict[str, object] = {
        "$schema": schema["$schema"],
        "$defs": schema["$defs"],
        "$ref": ref,
    }
    Draft202012Validator.check_schema(schema)
    validator: Any = Draft202012Validator(wrapper)
    return validator


def _load(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def _format_errors(error: ValidationError) -> str:
    parts = [error.message]
    for item in error.context:
        parts.append(item.message)
        for nested in item.context:
            parts.append(nested.message)
    return " | ".join(parts)


def test_schema_declares_protocol_methods_and_events() -> None:
    schema = _schema()
    assert schema["protocol"] == "CHAT-C1/v0"
    methods = schema["methods"]
    events = schema["events"]
    assert isinstance(methods, dict)
    assert isinstance(events, dict)
    typed_methods = cast(dict[str, object], methods)
    typed_events = cast(dict[str, object], events)
    assert set(typed_methods) == {
        "session.open",
        "message.list",
        "message.send",
        "reply.stop",
        "operation.get",
        "state.sync",
        "history.clear",
        "approval.list",
        "approval.resolve",
        "session.list",
        "session.create",
        "session.rename",
        "session.delete",
        "queue.list",
        "queue.edit",
        "queue.cancel",
        "note.undo",
    }
    assert set(typed_events) == {
        "run.started",
        "message.delta",
        "reply.terminal",
        "state.changed",
        "approval.requested",
        "session.status",
        "queue.updated",
        "tool.progress",
        "note.written",
    }


def test_valid_examples_pass() -> None:
    schema = _schema()
    valid = _index()["valid"]
    assert isinstance(valid, dict)
    typed_valid = cast(dict[str, object], valid)
    assert typed_valid
    for name, spec in typed_valid.items():
        payload = _load(EXAMPLES / "valid" / name)
        assert isinstance(spec, dict)
        typed_spec = cast(dict[str, object], spec)
        if "$ref" in typed_spec:
            ref = typed_spec["$ref"]
            assert isinstance(ref, str)
            _validator_for(schema, ref).validate(payload)
            continue
        result_ref = typed_spec["result"]
        assert isinstance(result_ref, str)
        assert isinstance(payload, dict)
        typed_payload = cast(dict[str, object], payload)
        assert "id" in typed_payload
        _validator_for(schema, result_ref).validate(typed_payload["result"])


def test_invalid_examples_fail_with_reason() -> None:
    schema = _schema()
    invalid = _index()["invalid"]
    assert isinstance(invalid, dict)
    typed_invalid = cast(dict[str, dict[str, object]], invalid)
    assert typed_invalid
    for name, spec in typed_invalid.items():
        payload = _load(EXAMPLES / "invalid" / name)
        ref = spec["$ref"]
        reason = spec["reason"]
        assert isinstance(ref, str)
        assert isinstance(reason, str)
        validator = _validator_for(schema, ref)
        try:
            validator.validate(payload)
        except ValidationError as exc:
            rendered = _format_errors(exc)
            assert reason in rendered, rendered
        else:
            raise AssertionError(f"{name} 应当失败")


def _copy_generated_sources(generated_src: Path, replica: Path) -> None:
    for path in generated_src.rglob("*"):
        if not path.is_file():
            continue
        if "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        target = replica / path.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")


def test_generated_types_match_schema() -> None:
    assert check_generated(ROOT) == []


def test_generated_pycache_does_not_fail_check(tmp_path: Path) -> None:
    replica = tmp_path / "repo"
    schema_src = SCHEMA_PATH.read_text(encoding="utf-8")
    generated_src = ROOT / "contracts" / "generated"
    (replica / "contracts" / "schemas").mkdir(parents=True)
    (replica / "contracts" / "schemas" / "chat-c1.v0.schema.json").write_text(
        schema_src,
        encoding="utf-8",
    )
    _copy_generated_sources(generated_src, replica)
    pycache = replica / "contracts" / "generated" / "python" / "__pycache__"
    pycache.mkdir(parents=True)
    (pycache / "chat_c1.cpython-312.pyc").write_bytes(b"fake-pyc")
    assert check_generated(replica) == []


def test_mutating_schema_without_regen_fails_check(tmp_path: Path) -> None:
    replica = tmp_path / "repo"
    schema_src = SCHEMA_PATH.read_text(encoding="utf-8")
    generated_src = ROOT / "contracts" / "generated"
    (replica / "contracts" / "schemas").mkdir(parents=True)
    (replica / "contracts" / "schemas" / "chat-c1.v0.schema.json").write_text(
        schema_src,
        encoding="utf-8",
    )
    _copy_generated_sources(generated_src, replica)
    mutated = schema_src.replace('"BUSY"', '"BUSY2"', 1)
    (replica / "contracts" / "schemas" / "chat-c1.v0.schema.json").write_text(
        mutated,
        encoding="utf-8",
    )
    errors = check_generated(replica)
    assert errors
