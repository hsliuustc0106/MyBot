"""Strict-typed YAML loading for GitHub workflow files."""

from __future__ import annotations

from typing import cast

import yaml


def load_yaml_mapping(text: str) -> dict[str, object]:
    loaded: object = yaml.safe_load(text)
    mapping = as_mapping(loaded)
    # PyYAML treats the GitHub key `on` as boolean true.
    if "on" not in mapping and "True" in mapping:
        mapping["on"] = mapping.pop("True")
    return mapping


def as_mapping(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, object] = {}
    mapping = cast(dict[object, object], value)
    for key, item in mapping.items():
        result[str(key)] = item
    return result


def as_list(value: object) -> list[object]:
    if not isinstance(value, list):
        return []
    sequence = cast(list[object], value)
    return list(sequence)


def as_optional_str(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, str):
        return value
    return str(value)


def is_truthy(value: object) -> bool:
    if value is True:
        return True
    if isinstance(value, str):
        return value.strip().lower() in {"true", "yes", "on", "1"}
    return False
