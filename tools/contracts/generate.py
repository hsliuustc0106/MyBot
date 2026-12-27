"""Generate Python and TypeScript types from the CHAT-C1 JSON Schema.

The generator reads contracts/schemas/chat-c1.v0.schema.json and writes
deterministic files under contracts/generated/. CI runs --check and fails
when the committed files differ from a fresh generation.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import cast

SCHEMA_RELATIVE = Path("contracts/schemas/chat-c1.v0.schema.json")
GENERATED_INIT_RELATIVE = Path("contracts/generated/__init__.py")
PYTHON_RELATIVE = Path("contracts/generated/python/chat_c1.py")
PYTHON_INIT_RELATIVE = Path("contracts/generated/python/__init__.py")
TS_RELATIVE = Path("contracts/generated/ts/chat_c1.ts")
HEADER_PY = '''\
"""Generated from contracts/schemas/chat-c1.v0.schema.json. Do not edit."""

from __future__ import annotations

from typing import Literal, NotRequired, TypedDict
'''


def repo_root_from_here() -> Path:
    return Path(__file__).resolve().parents[2]


def load_schema(root: Path) -> dict[str, object]:
    path = root / SCHEMA_RELATIVE
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("CHAT-C1 schema must be a JSON object")
    return cast(dict[str, object], payload)


def generate_files(root: Path) -> dict[Path, str]:
    schema = load_schema(root)
    defs = _defs(schema)
    python_body = _render_python(schema, defs)
    ts_body = _render_ts(schema, defs)
    init_body = (
        '"""Generated CHAT-C1 types."""\n\n'
        "from contracts.generated.python.chat_c1 import PROTOCOL\n\n"
        '__all__ = ["PROTOCOL"]\n'
    )
    generated_init = '"""Generated contract types."""\n'
    return {
        GENERATED_INIT_RELATIVE: generated_init,
        PYTHON_RELATIVE: python_body,
        PYTHON_INIT_RELATIVE: init_body,
        TS_RELATIVE: ts_body,
    }


def write_generated(root: Path) -> None:
    for relative, content in generate_files(root).items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")


def check_generated(root: Path) -> list[str]:
    schema_path = root / SCHEMA_RELATIVE
    generated_dir = root / "contracts" / "generated"
    if not schema_path.is_file():
        if generated_dir.exists():
            return ["contracts/generated 存在但缺少 contracts/schemas/chat-c1.v0.schema.json"]
        return []
    errors: list[str] = []
    try:
        expected = generate_files(root)
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        return [f"无法根据当前 schema 生成类型: {exc}"]
    for relative, content in expected.items():
        path = root / relative
        if not path.is_file():
            errors.append(f"缺少生成文件 {relative.as_posix()}")
            continue
        actual = path.read_text(encoding="utf-8")
        if actual != content:
            errors.append(f"{relative.as_posix()} 与当前 schema 不一致，请重新运行生成器")
    if generated_dir.is_dir():
        expected_paths = {(root / relative).resolve() for relative in expected}
        for path in sorted(generated_dir.rglob("*")):
            if not path.is_file() or path.resolve() in expected_paths:
                continue
            if "__pycache__" in path.parts or path.suffix == ".pyc":
                continue
            relative = path.relative_to(root).as_posix()
            errors.append(f"未预期的生成文件 {relative}")
    return errors


def _defs(schema: dict[str, object]) -> dict[str, dict[str, object]]:
    raw = schema.get("$defs")
    if not isinstance(raw, dict):
        raise ValueError("schema 缺少 $defs")
    result: dict[str, dict[str, object]] = {}
    mapping = cast(dict[object, object], raw)
    for key, value in mapping.items():
        if not isinstance(key, str) or not isinstance(value, dict):
            raise ValueError("schema $defs 项必须是对象")
        result[key] = cast(dict[str, object], value)
    return result


def _render_python(schema: dict[str, object], defs: dict[str, dict[str, object]]) -> str:
    protocol = schema.get("protocol")
    if protocol != "CHAT-C1/v0":
        raise ValueError("schema protocol 必须是 CHAT-C1/v0")
    lines = [HEADER_PY, 'PROTOCOL: Literal["CHAT-C1/v0"] = "CHAT-C1/v0"', ""]
    simple_aliases: list[str] = []
    union_aliases: list[str] = []
    classes: list[str] = []
    for name, definition in defs.items():
        rendered_alias, rendered_class = _python_def(name, definition, defs)
        if rendered_class is not None:
            classes.append(rendered_class)
        elif rendered_alias is not None:
            if "oneOf" in definition:
                union_aliases.append(rendered_alias)
            else:
                simple_aliases.append(rendered_alias)
    lines.extend(simple_aliases)
    if simple_aliases:
        lines.append("")
        lines.append("")
    for rendered_class in classes:
        lines.append(rendered_class.rstrip("\n"))
        lines.append("")
        lines.append("")
    lines.extend(union_aliases)
    if union_aliases:
        lines.append("")
    methods = schema.get("methods")
    events = schema.get("events")
    if not isinstance(methods, dict) or not isinstance(events, dict):
        raise ValueError("schema 必须包含 methods 与 events")
    method_map = cast(dict[object, object], methods)
    event_map = cast(dict[object, object], events)
    lines.append("METHODS: tuple[str, ...] = (")
    for method_name in method_map:
        lines.append(f"    {json.dumps(str(method_name))},")
    lines.append(")")
    lines.append("EVENTS: tuple[str, ...] = (")
    for event_name in event_map:
        lines.append(f"    {json.dumps(str(event_name))},")
    lines.append(")")
    lines.append("")
    return "\n".join(lines)


def _python_def(
    name: str,
    definition: dict[str, object],
    defs: dict[str, dict[str, object]],
) -> tuple[str | None, str | None]:
    if definition.get("type") == "object" and "properties" in definition:
        return None, _python_typed_dict(name, definition, defs)
    return f"{name} = {_python_type(definition, defs)}", None


def _python_typed_dict(
    name: str,
    definition: dict[str, object],
    defs: dict[str, dict[str, object]],
) -> str:
    properties = definition.get("properties")
    if not isinstance(properties, dict):
        raise ValueError(f"{name} 缺少 properties")
    required = _required_names(definition.get("required", []))
    lines = [f"class {name}(TypedDict):"]
    property_map = cast(dict[object, object], properties)
    if not property_map:
        lines.append("    pass")
        return "\n".join(lines) + "\n"
    for key, value in property_map.items():
        if not isinstance(key, str) or not isinstance(value, dict):
            raise ValueError(f"{name} 的属性无效")
        annotation = _python_type(cast(dict[str, object], value), defs)
        if key in required:
            lines.append(f"    {key}: {annotation}")
        else:
            lines.append(f"    {key}: NotRequired[{annotation}]")
    return "\n".join(lines) + "\n"


def _python_type(schema: dict[str, object], defs: dict[str, dict[str, object]]) -> str:
    ref = schema.get("$ref")
    if isinstance(ref, str):
        return _ref_name(ref)
    if "const" in schema:
        return f"Literal[{json.dumps(schema['const'])}]"
    enum = schema.get("enum")
    if isinstance(enum, list):
        rendered = ", ".join(json.dumps(item) for item in cast(list[object], enum))
        literal = f"Literal[{rendered}]"
        if len(literal) <= 88:
            return literal
        inner = ",\n    ".join(json.dumps(item) for item in cast(list[object], enum))
        return f"Literal[\n    {inner},\n]"
    one_of = schema.get("oneOf")
    if isinstance(one_of, list):
        parts = [_python_type(_as_schema(item), defs) for item in cast(list[object], one_of)]
        return _python_union(parts)
    schema_type = schema.get("type")
    if schema_type == "string":
        return "str"
    if schema_type == "integer":
        return "int"
    if schema_type == "boolean":
        return "bool"
    if schema_type == "null":
        return "None"
    if schema_type == "array":
        items = schema.get("items")
        item_type = _python_type(_as_schema(items), defs) if items is not None else "object"
        return f"list[{item_type}]"
    if schema_type == "object":
        return "dict[str, object]"
    if isinstance(schema_type, list):
        parts = [_python_type({"type": item}, defs) for item in cast(list[object], schema_type)]
        return _python_union(parts)
    return "object"


def _python_union(parts: list[str]) -> str:
    rendered = " | ".join(parts)
    if len(rendered) <= 88:
        return rendered
    inner = "\n    | ".join(parts)
    return f"(\n    {inner}\n)"


def _required_names(raw: object) -> set[str]:
    if not isinstance(raw, list):
        return set()
    names: set[str] = set()
    for item in cast(list[object], raw):
        if isinstance(item, str):
            names.add(item)
    return names


def _render_ts(schema: dict[str, object], defs: dict[str, dict[str, object]]) -> str:
    protocol = schema.get("protocol")
    if protocol != "CHAT-C1/v0":
        raise ValueError("schema protocol 必须是 CHAT-C1/v0")
    lines = ['export const PROTOCOL = "CHAT-C1/v0" as const;', ""]
    for name, definition in defs.items():
        lines.append(_ts_def(name, definition, defs))
        lines.append("")
    methods = schema.get("methods")
    events = schema.get("events")
    if not isinstance(methods, dict) or not isinstance(events, dict):
        raise ValueError("schema 必须包含 methods 与 events")
    method_map = cast(dict[object, object], methods)
    event_map = cast(dict[object, object], events)
    method_lits = " | ".join(json.dumps(str(name)) for name in method_map)
    event_lits = " | ".join(json.dumps(str(name)) for name in event_map)
    lines.append(f"export type MethodName = {method_lits};")
    lines.append(f"export type EventName = {event_lits};")
    lines.append("")
    return "\n".join(lines)


def _ts_def(
    name: str,
    definition: dict[str, object],
    defs: dict[str, dict[str, object]],
) -> str:
    if definition.get("type") == "object" and "properties" in definition:
        return _ts_interface(name, definition, defs)
    return f"export type {name} = {_ts_type(definition, defs)};"


def _ts_interface(
    name: str,
    definition: dict[str, object],
    defs: dict[str, dict[str, object]],
) -> str:
    properties = definition.get("properties")
    if not isinstance(properties, dict):
        raise ValueError(f"{name} 缺少 properties")
    required = _required_names(definition.get("required", []))
    lines = [f"export interface {name} {{"]
    property_map = cast(dict[object, object], properties)
    for key, value in property_map.items():
        if not isinstance(key, str) or not isinstance(value, dict):
            raise ValueError(f"{name} 的属性无效")
        optional = "" if key in required else "?"
        lines.append(f"  {key}{optional}: {_ts_type(cast(dict[str, object], value), defs)};")
    lines.append("}")
    return "\n".join(lines)


def _ts_type(schema: dict[str, object], defs: dict[str, dict[str, object]]) -> str:
    ref = schema.get("$ref")
    if isinstance(ref, str):
        return _ref_name(ref)
    if "const" in schema:
        return json.dumps(schema["const"])
    enum = schema.get("enum")
    if isinstance(enum, list):
        return " | ".join(json.dumps(item) for item in cast(list[object], enum))
    one_of = schema.get("oneOf")
    if isinstance(one_of, list):
        return " | ".join(_ts_type(_as_schema(item), defs) for item in cast(list[object], one_of))
    schema_type = schema.get("type")
    if schema_type == "string":
        return "string"
    if schema_type == "integer":
        return "number"
    if schema_type == "boolean":
        return "boolean"
    if schema_type == "null":
        return "null"
    if schema_type == "array":
        items = schema.get("items")
        item_type = _ts_type(_as_schema(items), defs) if items is not None else "unknown"
        return f"Array<{item_type}>"
    if schema_type == "object":
        return "Record<string, unknown>"
    if isinstance(schema_type, list):
        return " | ".join(
            _ts_type({"type": item}, defs) for item in cast(list[object], schema_type)
        )
    return "unknown"


def _ref_name(ref: str) -> str:
    prefix = "#/$defs/"
    if not ref.startswith(prefix):
        raise ValueError(f"只支持本地 $defs 引用: {ref}")
    return ref[len(prefix) :]


def _as_schema(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError("schema 节点必须是对象")
    return cast(dict[str, object], value)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.contracts.generate",
        description="从 CHAT-C1 JSON Schema 生成 Python 与 TypeScript 类型。",
    )
    parser.add_argument("--root", type=Path, default=repo_root_from_here())
    parser.add_argument(
        "--check",
        action="store_true",
        help="只检查生成物是否与 schema 一致，不写文件",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if args.check:
        errors = check_generated(root)
        if errors:
            for error in errors:
                print(error, file=sys.stderr)
            return 1
        print("contracts: generated types match schema")
        return 0
    write_generated(root)
    print("contracts: wrote generated types")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
