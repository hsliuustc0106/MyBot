"""Typed JSON object helpers for ACP and checksum files."""

from __future__ import annotations

import json
from typing import cast

JsonDict = dict[str, object]


def as_json_dict(value: object) -> JsonDict | None:
    if not isinstance(value, dict):
        return None
    typed = cast(dict[object, object], value)
    result: JsonDict = {}
    for key, item in typed.items():
        if isinstance(key, str):
            result[key] = item
    return result


def load_json_dict(raw: str) -> JsonDict | None:
    try:
        payload: object = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return as_json_dict(payload)
