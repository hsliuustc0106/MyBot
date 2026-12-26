"""AG-08: contract files under contracts/ must be well-formed and consistent.

When contracts/ is absent or empty, the rule passes. S1 requires generated
Python and TypeScript under contracts/generated/ to match the current schema.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import yaml

from tools.archgate.models import RepoContext, Violation
from tools.archgate.paths import posix_relative

_CONTRACTS_DIR = "contracts"
_MANIFEST_NAMES = ("manifest.yaml", "manifest.yml", "manifest.json")
_DATA_SUFFIXES = frozenset({".json", ".yaml", ".yml"})
_GENERATED_SUFFIXES = frozenset({".py", ".ts"})
_ALLOWED_EXTRA_NAMES = frozenset({"README.md", ".gitkeep"})
_UNLISTED_PREFIXES = ("examples/", "generated/")
_MANIFEST_KEYS = frozenset({"schema_version", "contracts"})
_ENTRY_KEYS = frozenset({"id", "path"})
_CHAT_C1_SCHEMA = Path("contracts/schemas/chat-c1.v0.schema.json")


def check_ag08(context: RepoContext) -> list[Violation]:
    contracts_dir = context.root / _CONTRACTS_DIR
    if not contracts_dir.exists():
        return []
    if not contracts_dir.is_dir():
        return [
            Violation(
                rule_id="AG-08",
                path=_CONTRACTS_DIR,
                message="contracts 必须是目录",
            )
        ]

    violations: list[Violation] = []
    data_files: dict[str, Path] = {}
    manifest_path: Path | None = None
    for path in sorted(contracts_dir.rglob("*")):
        if not path.is_file():
            continue
        if "__pycache__" in path.parts or path.suffix.lower() in {".pyc", ".pyo"}:
            continue
        relative = posix_relative(context.root, path)
        if path.name in _ALLOWED_EXTRA_NAMES:
            continue
        posix = path.relative_to(contracts_dir).as_posix()
        suffix = path.suffix.lower()
        if posix.startswith("generated/") and suffix in _GENERATED_SUFFIXES:
            continue
        if suffix not in _DATA_SUFFIXES:
            violations.append(
                Violation(
                    rule_id="AG-08",
                    path=relative,
                    message=(
                        "契约目录只允许 JSON、YAML、README.md 与 contracts/generated/ 下的类型文件"
                    ),
                )
            )
            continue
        parsed, error = _parse_contract_file(path)
        if error is not None:
            violations.append(Violation(rule_id="AG-08", path=relative, message=error))
            continue
        if path.name in _MANIFEST_NAMES and path.parent == contracts_dir:
            if manifest_path is not None:
                violations.append(
                    Violation(
                        rule_id="AG-08",
                        path=relative,
                        message="contracts/ 只能有一份 manifest",
                    )
                )
            else:
                manifest_path = path
                violations.extend(_validate_manifest_shape(relative, parsed))
            continue
        if posix.startswith(_UNLISTED_PREFIXES):
            continue
        data_files[posix] = path

    if not data_files and manifest_path is None:
        return violations

    if data_files and manifest_path is None:
        violations.append(
            Violation(
                rule_id="AG-08",
                path=_CONTRACTS_DIR,
                message="存在契约文件但缺少 contracts/manifest.yaml、manifest.yml 或 manifest.json",
            )
        )
        violations.extend(_check_generated_consistency(context.root))
        return violations

    if manifest_path is None:
        violations.extend(_check_generated_consistency(context.root))
        return violations

    parsed, error = _parse_contract_file(manifest_path)
    if error is not None or parsed is None:
        violations.extend(_check_generated_consistency(context.root))
        return violations
    violations.extend(
        _validate_manifest_consistency(
            context.root,
            contracts_dir,
            manifest_path,
            parsed,
            data_files,
        )
    )
    violations.extend(_check_generated_consistency(context.root))
    return violations


def _check_generated_consistency(root: Path) -> list[Violation]:
    schema_path = root / _CHAT_C1_SCHEMA
    generated_dir = root / "contracts" / "generated"
    if not schema_path.is_file() and not generated_dir.exists():
        return []
    try:
        from tools.contracts.generate import check_generated
    except ImportError as exc:
        return [
            Violation(
                rule_id="AG-08",
                path="tools/contracts/generate.py",
                message=f"无法加载契约类型生成器: {exc}",
            )
        ]
    errors = check_generated(root)
    return [
        Violation(rule_id="AG-08", path="contracts/generated", message=error) for error in errors
    ]


def _parse_contract_file(path: Path) -> tuple[object | None, str | None]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return None, f"无法读取契约文件: {exc}"
    except UnicodeDecodeError:
        return None, "契约文件不是 UTF-8"
    suffix = path.suffix.lower()
    try:
        if suffix == ".json":
            loaded: object = json.loads(text)
        else:
            loaded = yaml.safe_load(text)
    except json.JSONDecodeError as exc:
        return None, f"不是合法 JSON: {exc}"
    except yaml.YAMLError as exc:
        return None, f"不是合法 YAML: {exc}"
    return loaded, None


def _validate_manifest_shape(relative: str, parsed: object | None) -> list[Violation]:
    if not isinstance(parsed, dict):
        return [
            Violation(
                rule_id="AG-08",
                path=relative,
                message="manifest 必须是对象",
            )
        ]
    mapping = cast(dict[object, object], parsed)
    keys = {str(key) for key in mapping}
    unknown = sorted(keys - _MANIFEST_KEYS)
    missing = sorted(_MANIFEST_KEYS - keys)
    violations: list[Violation] = []
    if unknown:
        violations.append(
            Violation(
                rule_id="AG-08",
                path=relative,
                message="manifest 含未知字段: " + ", ".join(unknown),
            )
        )
    if missing:
        violations.append(
            Violation(
                rule_id="AG-08",
                path=relative,
                message="manifest 缺少字段: " + ", ".join(missing),
            )
        )
        return violations
    version = mapping.get("schema_version")
    if version != 1:
        violations.append(
            Violation(
                rule_id="AG-08",
                path=relative,
                message="manifest schema_version 必须为 1",
            )
        )
    contracts = mapping.get("contracts")
    if not isinstance(contracts, list):
        violations.append(
            Violation(
                rule_id="AG-08",
                path=relative,
                message="manifest contracts 必须是数组",
            )
        )
    return violations


def _validate_manifest_consistency(
    root: Path,
    contracts_dir: Path,
    manifest_path: Path,
    parsed: object,
    data_files: dict[str, Path],
) -> list[Violation]:
    relative_manifest = posix_relative(root, manifest_path)
    if not isinstance(parsed, dict):
        return []
    mapping = cast(dict[object, object], parsed)
    raw_contracts = mapping.get("contracts")
    if not isinstance(raw_contracts, list):
        return []
    contract_entries = cast(list[object], raw_contracts)

    violations: list[Violation] = []
    listed: dict[str, str] = {}
    seen_ids: set[str] = set()
    for index, raw_entry in enumerate(contract_entries):
        entry_label = f"{relative_manifest}[{index}]"
        if not isinstance(raw_entry, dict):
            violations.append(
                Violation(
                    rule_id="AG-08",
                    path=relative_manifest,
                    message=f"{entry_label} 必须是对象",
                )
            )
            continue
        entry = cast(dict[object, object], raw_entry)
        keys = {str(key) for key in entry}
        unknown = sorted(keys - _ENTRY_KEYS)
        if unknown:
            violations.append(
                Violation(
                    rule_id="AG-08",
                    path=relative_manifest,
                    message=f"{entry_label} 含未知字段: " + ", ".join(unknown),
                )
            )
        contract_id = entry.get("id")
        contract_path = entry.get("path")
        if not isinstance(contract_id, str) or not contract_id.strip():
            violations.append(
                Violation(
                    rule_id="AG-08",
                    path=relative_manifest,
                    message=f"{entry_label} 缺少非空 id",
                )
            )
        elif contract_id in seen_ids:
            violations.append(
                Violation(
                    rule_id="AG-08",
                    path=relative_manifest,
                    message=f"契约 id 重复: {contract_id}",
                )
            )
        else:
            seen_ids.add(contract_id)
        if not isinstance(contract_path, str) or not contract_path.strip():
            violations.append(
                Violation(
                    rule_id="AG-08",
                    path=relative_manifest,
                    message=f"{entry_label} 缺少非空 path",
                )
            )
            continue
        normalized = Path(contract_path)
        if normalized.is_absolute() or ".." in normalized.parts:
            violations.append(
                Violation(
                    rule_id="AG-08",
                    path=relative_manifest,
                    message=f"{entry_label} path 必须是 contracts/ 内的相对路径",
                )
            )
            continue
        posix = normalized.as_posix()
        target = (contracts_dir / normalized).resolve()
        try:
            target.relative_to(contracts_dir.resolve())
        except ValueError:
            violations.append(
                Violation(
                    rule_id="AG-08",
                    path=relative_manifest,
                    message=f"{entry_label} path 逃出 contracts/",
                )
            )
            continue
        if posix in listed:
            violations.append(
                Violation(
                    rule_id="AG-08",
                    path=relative_manifest,
                    message=f"契约 path 重复: {posix}",
                )
            )
        listed[posix] = contract_id if isinstance(contract_id, str) else posix
        if posix not in data_files:
            violations.append(
                Violation(
                    rule_id="AG-08",
                    path=relative_manifest,
                    message=f"manifest 指向的契约文件不存在: {posix}",
                )
            )

    for posix in sorted(data_files):
        if posix not in listed:
            violations.append(
                Violation(
                    rule_id="AG-08",
                    path=posix_relative(root, data_files[posix]),
                    message="契约文件未在 manifest 中登记",
                )
            )
    return violations
