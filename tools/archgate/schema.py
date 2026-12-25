"""Load and validate component.toml against the JSON Schema."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from tools.archgate.models import ComponentManifest

SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "component.schema.json"


def load_schema() -> dict[str, object]:
    payload = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise SchemaError("component schema must be a JSON object")
    return cast(dict[str, object], payload)


def schema_validator() -> Draft202012Validator:
    schema = load_schema()
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def load_manifest(path: Path) -> dict[str, object]:
    with path.open("rb") as handle:
        loaded = tomllib.load(handle)
    return cast(dict[str, object], loaded)


def validate_manifest_data(
    data: dict[str, object],
) -> tuple[ComponentManifest | None, list[str]]:
    validator = cast(Any, schema_validator())
    raw_errors = list(validator.iter_errors(data))
    errors = [
        _format_schema_error(str(error.message), str(error.json_path))
        for error in sorted(raw_errors, key=lambda item: str(item.json_path))
    ]
    if errors:
        return None, errors
    return _to_manifest(data), []


def _format_schema_error(message: str, json_path: str) -> str:
    location = json_path if json_path else "$"
    return f"schema {location}: {message}"


def _as_str_tuple(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    items: list[str] = []
    for item in cast(list[object], value):
        if isinstance(item, str):
            items.append(item)
    return tuple(items)


def _nested_list(data: dict[str, object], table: str, key: str) -> tuple[str, ...]:
    nested = data.get(table)
    if not isinstance(nested, dict):
        return ()
    typed = cast(dict[str, object], nested)
    return _as_str_tuple(typed.get(key))


def _require_str(data: dict[str, object], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str):
        raise TypeError(f"{key} must be a string")
    return value


def _to_manifest(data: dict[str, object]) -> ComponentManifest:
    return ComponentManifest(
        name=_require_str(data, "name"),
        kind=_require_str(data, "kind"),
        language=_require_str(data, "language"),
        owner=_require_str(data, "owner"),
        summary=_require_str(data, "summary"),
        public_interfaces=_nested_list(data, "interfaces", "public"),
        sole_writer=_nested_list(data, "state", "sole_writer"),
        allowed_dependencies=_nested_list(data, "dependencies", "allowed"),
        test_roots=_nested_list(data, "tests", "roots"),
    )
