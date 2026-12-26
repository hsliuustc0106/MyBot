"""Fail-closed case registry loader and validator."""

from __future__ import annotations

import datetime as dt
import json
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import yaml

CATALOG_RELATIVE = Path("testing/catalog/cases.yaml")
SCHEMA_RELATIVE = Path("testing/catalog/cases.schema.json")
REPO_CASE_ROOTS: tuple[str, ...] = (
    "tools/ci/tests",
    "tools/archgate/tests",
    "testing",
)
SKIP_DIR_NAMES: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        ".ruff_cache",
        ".pytest_cache",
        ".mypy_cache",
        ".pyright",
        ".uv",
        ".cache",
        "htmlcov",
        "__pycache__",
        "node_modules",
    }
)
_LANES = frozenset({"L0", "L1", "L2", "L3"})
_STATUSES = frozenset({"active", "quarantined"})


@dataclass(frozen=True)
class Quarantine:
    issue: str
    expires: dt.date


@dataclass(frozen=True)
class Case:
    id: str
    path: str
    lane: str
    status: str
    real_participants: tuple[str, ...]
    fake_participants: tuple[str, ...]
    quarantine: Quarantine | None


@dataclass(frozen=True)
class Registry:
    schema_version: int
    cases: tuple[Case, ...]


@dataclass(frozen=True)
class ValidationResult:
    registry: Registry | None
    errors: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.errors and self.registry is not None


def schema_path(root: Path) -> Path:
    return (root / SCHEMA_RELATIVE).resolve()


def catalog_path(root: Path) -> Path:
    return (root / CATALOG_RELATIVE).resolve()


def load_schema(root: Path) -> dict[str, object]:
    from jsonschema.exceptions import SchemaError

    path = schema_path(root)
    if not path.is_file():
        raise SchemaError(f"缺少注册表 schema：{SCHEMA_RELATIVE.as_posix()}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise SchemaError("cases schema 必须是 JSON 对象")
    return cast(dict[str, object], payload)


def schema_validator(root: Path) -> Any:
    from jsonschema import Draft202012Validator

    schema = load_schema(root)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def validate_registry(root: Path, *, today: dt.date | None = None) -> ValidationResult:
    resolved = root.resolve()
    if not resolved.is_dir():
        return ValidationResult(None, (f"仓库根不存在或不是目录：{resolved}",))

    errors: list[str] = []
    catalog = catalog_path(resolved)
    schema_file = schema_path(resolved)
    if not schema_file.is_file():
        errors.append(f"缺少注册表 schema：{SCHEMA_RELATIVE.as_posix()}")
    if not catalog.is_file():
        errors.append(f"缺少用例注册表：{CATALOG_RELATIVE.as_posix()}")
    if errors:
        return ValidationResult(None, tuple(errors))

    try:
        raw = _load_catalog_mapping(catalog)
    except ValueError as exc:
        return ValidationResult(None, (str(exc),))

    try:
        validator = schema_validator(resolved)
    except Exception as exc:
        return ValidationResult(None, (f"无法加载注册表 schema：{exc}",))

    schema_errors = [
        _format_schema_error(str(error.message), str(error.json_path))
        for error in sorted(validator.iter_errors(raw), key=lambda item: str(item.json_path))
    ]
    errors.extend(schema_errors)

    registry = _to_registry(raw) if not schema_errors else None
    try:
        semantic_errors = _semantic_errors(
            resolved,
            raw,
            registry,
            today=today or dt.datetime.now(dt.UTC).date(),
        )
    except ValueError as exc:
        return ValidationResult(None, (str(exc),))
    errors.extend(semantic_errors)
    if errors:
        return ValidationResult(None, tuple(errors))
    assert registry is not None
    return ValidationResult(registry, ())


def registered_case_roots(root: Path) -> tuple[Path, ...]:
    roots, _errors = _registered_case_roots(root)
    return roots


def discover_case_files(root: Path) -> tuple[str, ...]:
    found, errors = _discover_case_files(root)
    if errors:
        raise ValueError(errors[0])
    return found


def is_case_file(path: Path) -> bool:
    name = path.name
    if name.startswith("test_") and path.suffix == ".py":
        return True
    if name.endswith("_test.py"):
        return True
    if name.endswith(".test.ts") or name.endswith(".spec.ts"):
        return True
    return name.endswith(".test.js") or name.endswith(".spec.js")


def cases_for_lane(
    registry: Registry,
    lane: str,
    *,
    include_quarantined: bool = False,
) -> tuple[Case, ...]:
    selected = [
        case
        for case in registry.cases
        if case.lane == lane and (include_quarantined or case.status == "active")
    ]
    selected.sort(key=lambda case: case.id)
    return tuple(selected)


def _load_catalog_mapping(path: Path) -> dict[str, object]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"无法读取 {CATALOG_RELATIVE.as_posix()}：{exc}") from exc
    except UnicodeDecodeError as exc:
        raise ValueError(f"{CATALOG_RELATIVE.as_posix()} 不是 UTF-8") from exc
    try:
        loaded: object = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ValueError(f"{CATALOG_RELATIVE.as_posix()} 无法解析：{exc}") from exc
    normalized = _normalize_yaml(loaded)
    if not isinstance(normalized, dict):
        raise ValueError(f"{CATALOG_RELATIVE.as_posix()} 必须是 YAML 映射")
    return cast(dict[str, object], normalized)


def _normalize_yaml(value: object) -> object:
    if isinstance(value, dt.datetime):
        if value.tzinfo is not None or value.time() != dt.time(0, 0):
            return value.isoformat()
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, dict):
        mapping = cast(dict[object, object], value)
        result: dict[str, object] = {}
        for key, item in mapping.items():
            result[str(key)] = _normalize_yaml(item)
        return result
    if isinstance(value, list):
        sequence = cast(list[object], value)
        return [_normalize_yaml(item) for item in sequence]
    return value


def _format_schema_error(message: str, json_path: str) -> str:
    location = json_path if json_path else "$"
    return f"schema {location}: {message}"


def _to_registry(data: dict[str, object]) -> Registry | None:
    version = data.get("schema_version")
    raw_cases = data.get("cases")
    if not isinstance(version, int) or not isinstance(raw_cases, list):
        return None
    cases: list[Case] = []
    for item in cast(list[object], raw_cases):
        parsed = _to_case(item)
        if parsed is None:
            return None
        cases.append(parsed)
    return Registry(schema_version=version, cases=tuple(cases))


def _to_case(value: object) -> Case | None:
    if not isinstance(value, dict):
        return None
    data = cast(dict[str, object], value)
    case_id = data.get("id")
    path = data.get("path")
    lane = data.get("lane")
    status = data.get("status")
    participants = data.get("participants")
    if not (
        isinstance(case_id, str)
        and isinstance(path, str)
        and isinstance(lane, str)
        and isinstance(status, str)
        and isinstance(participants, dict)
    ):
        return None
    typed_participants = cast(dict[str, object], participants)
    real = _string_tuple(typed_participants.get("real"))
    fake = _string_tuple(typed_participants.get("fake"))
    quarantine = _to_quarantine(data.get("quarantine"))
    if status == "quarantined" and quarantine is None:
        return None
    return Case(
        id=case_id,
        path=path,
        lane=lane,
        status=status,
        real_participants=real,
        fake_participants=fake,
        quarantine=quarantine,
    )


def _to_quarantine(value: object) -> Quarantine | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        return None
    data = cast(dict[str, object], value)
    issue = data.get("issue")
    expires = data.get("expires")
    if not isinstance(issue, str) or not isinstance(expires, str):
        return None
    parsed = _parse_iso_date(expires)
    if parsed is None:
        return None
    return Quarantine(issue=issue, expires=parsed)


def _string_tuple(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        return ()
    items: list[str] = []
    for item in cast(list[object], value):
        if isinstance(item, str):
            items.append(item)
    return tuple(items)


def _semantic_errors(
    root: Path,
    raw: dict[str, object],
    registry: Registry | None,
    *,
    today: dt.date,
) -> list[str]:
    errors: list[str] = []
    raw_cases = raw.get("cases")
    if not isinstance(raw_cases, list):
        return errors

    seen_ids: dict[str, int] = {}
    seen_paths: dict[str, int] = {}
    registered_paths: set[str] = set()
    case_roots, _root_errors = _registered_case_roots(root)

    for index, item in enumerate(cast(list[object], raw_cases)):
        prefix = f"cases[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{prefix}: 注册项必须是映射")
            continue
        data = cast(dict[str, object], item)
        case_id = data.get("id")
        path_value = data.get("path")
        lane = data.get("lane")
        status = data.get("status")
        if isinstance(case_id, str):
            previous = seen_ids.get(case_id)
            if previous is not None:
                errors.append(
                    f"{prefix}: 重复的用例 id {case_id!r}（先前出现在 cases[{previous}]）"
                )
            else:
                seen_ids[case_id] = index
        if isinstance(lane, str) and lane not in _LANES:
            errors.append(f"{prefix}: 未知 lane {lane!r}")
        if isinstance(status, str) and status not in _STATUSES:
            errors.append(f"{prefix}: 未知 status {status!r}")

        path_error, relative = _case_path_error(root, path_value)
        if path_error is not None:
            errors.append(f"{prefix}: {path_error}")
        elif relative is not None:
            previous_path = seen_paths.get(relative)
            if previous_path is not None:
                errors.append(
                    f"{prefix}: 重复的用例路径 {relative!r}（先前出现在 cases[{previous_path}]）"
                )
            else:
                seen_paths[relative] = index
            registered_paths.add(relative)
            absolute = (root / relative).resolve()
            if not absolute.is_file():
                errors.append(f"{prefix}: 注册的用例文件不存在：{relative}")
            elif not is_case_file(absolute):
                errors.append(f"{prefix}: {relative} 不是用例文件")
            elif not _is_under_any(absolute, case_roots):
                errors.append(f"{prefix}: {relative} 不在已登记的测试根路径下")

        errors.extend(_participant_errors(prefix, lane, data.get("participants")))
        errors.extend(_quarantine_errors(prefix, status, data, today=today))

    disk_files, discover_errors = _discover_case_files(root)
    errors.extend(discover_errors)
    for relative in sorted(set(disk_files) - registered_paths):
        errors.append(f"未注册的用例文件：{relative}")
    if registry is None and not errors:
        errors.append("注册表无法解析为内部模型")
    return errors


def _case_path_error(root: Path, path_value: object) -> tuple[str | None, str | None]:
    if not isinstance(path_value, str) or path_value == "":
        return "path 必须是非空字符串", None
    if "\\" in path_value:
        return f"path 必须使用 POSIX 分隔符：{path_value!r}", None
    candidate = Path(path_value)
    if candidate.is_absolute() or path_value.startswith("/"):
        return f"path 必须是相对路径：{path_value!r}", None
    if any(part in {"", ".", ".."} for part in candidate.parts):
        return f"path 不得包含 '.' 或 '..'：{path_value!r}", None
    resolved = (root / candidate).resolve()
    try:
        relative = resolved.relative_to(root.resolve()).as_posix()
    except ValueError:
        return f"path 超出仓库根：{path_value!r}", None
    if relative != Path(path_value).as_posix():
        return f"path 必须是规范化的仓库相对路径：{path_value!r}", None
    return None, relative


def _participant_errors(prefix: str, lane: object, participants: object) -> list[str]:
    errors: list[str] = []
    if not isinstance(participants, dict):
        errors.append(f"{prefix}: participants 必须是映射")
        return errors
    typed = cast(dict[str, object], participants)
    real = typed.get("real")
    if not isinstance(real, list):
        errors.append(f"{prefix}: participants.real 必须是数组")
        return errors
    typed_real = cast(list[object], real)
    if lane in {"L2", "L3"} and len(typed_real) == 0:
        errors.append(f"{prefix}: L2/L3 的 participants.real 必须非空")
    for item in typed_real:
        if isinstance(item, str) and item.strip() == "":
            errors.append(f"{prefix}: participants.real 不得包含空白字符串")
            break
    fake = typed.get("fake")
    if isinstance(fake, list):
        for item in cast(list[object], fake):
            if isinstance(item, str) and item.strip() == "":
                errors.append(f"{prefix}: participants.fake 不得包含空白字符串")
                break
    return errors


def _quarantine_errors(
    prefix: str,
    status: object,
    data: dict[str, object],
    *,
    today: dt.date,
) -> list[str]:
    errors: list[str] = []
    quarantine = data.get("quarantine")
    if status == "quarantined":
        if not isinstance(quarantine, dict):
            errors.append(f"{prefix}: quarantined 必须带关联 issue 与到期日")
            return errors
        typed = cast(dict[str, object], quarantine)
        issue = typed.get("issue")
        expires = typed.get("expires")
        if not isinstance(issue, str) or issue == "":
            errors.append(f"{prefix}: quarantined 缺少关联 issue")
        if expires is None or expires == "":
            errors.append(f"{prefix}: quarantined 缺少到期日")
        elif not isinstance(expires, str):
            errors.append(f"{prefix}: 到期日必须是 YYYY-MM-DD 字符串")
        else:
            parsed = _parse_iso_date(expires)
            if parsed is None:
                errors.append(f"{prefix}: 到期日格式无效：{expires!r}（必须为 YYYY-MM-DD）")
            elif parsed < today:
                errors.append(f"{prefix}: 隔离已到期：{expires}（今日 {today.isoformat()}）")
        return errors
    if quarantine is not None:
        errors.append(f"{prefix}: status 为 active 时不得包含 quarantine")
    return errors


def _parse_iso_date(value: str) -> dt.date | None:
    try:
        parsed = dt.date.fromisoformat(value)
    except ValueError:
        return None
    if parsed.isoformat() != value:
        return None
    return parsed


def _registered_case_roots(root: Path) -> tuple[tuple[Path, ...], tuple[str, ...]]:
    resolved = root.resolve()
    roots: list[Path] = []
    for relative in REPO_CASE_ROOTS:
        candidate = (resolved / relative).resolve()
        relative_root = _posix_relative(resolved, candidate)
        if relative_root is None:
            return (), (f"测试根路径逃出仓库根：{relative}",)
        if candidate.is_dir():
            roots.append(candidate)
    component_roots, component_errors = _component_case_roots(resolved)
    roots.extend(component_roots)
    unique: list[Path] = []
    seen: set[Path] = set()
    for item in roots:
        if item not in seen:
            unique.append(item)
            seen.add(item)
    return tuple(unique), component_errors


def _discover_case_files(root: Path) -> tuple[tuple[str, ...], tuple[str, ...]]:
    resolved = root.resolve()
    found: list[str] = []
    errors: list[str] = []
    case_roots, root_errors = _registered_case_roots(resolved)
    errors.extend(root_errors)
    for case_root in case_roots:
        for path in _iter_files(case_root):
            if not is_case_file(path):
                continue
            relative = _posix_relative(resolved, path)
            if relative is None:
                shown = _display_path(resolved, path)
                errors.append(f"用例文件符号链接逃出仓库根：{shown}")
                continue
            found.append(relative)
    found.sort()
    return tuple(found), tuple(errors)


def _component_case_roots(root: Path) -> tuple[tuple[Path, ...], tuple[str, ...]]:
    components = root / "components"
    if not components.is_dir():
        return (), ()
    roots: list[Path] = []
    errors: list[str] = []
    for child in sorted(components.iterdir()):
        if not child.is_dir():
            continue
        manifest = child / "component.toml"
        relative_manifest = _display_path(root, manifest)
        if not manifest.is_file():
            errors.append(f"缺少 component.toml：{relative_manifest}")
            continue
        try:
            loaded = tomllib.loads(manifest.read_text(encoding="utf-8"))
        except OSError as exc:
            errors.append(f"无法读取 {relative_manifest}：{exc}")
            continue
        except UnicodeDecodeError:
            errors.append(f"{relative_manifest} 不是 UTF-8")
            continue
        except tomllib.TOMLDecodeError as exc:
            errors.append(f"{relative_manifest} 无法解析：{exc}")
            continue
        tests = loaded.get("tests")
        if not isinstance(tests, dict):
            errors.append(f"{relative_manifest} 缺少 tests.roots")
            continue
        declared = cast(dict[str, object], tests).get("roots")
        if not isinstance(declared, list):
            errors.append(f"{relative_manifest} 的 tests.roots 必须是数组")
            continue
        for item in cast(list[object], declared):
            if not isinstance(item, str) or item == "":
                errors.append(f"{relative_manifest} 的 tests.roots 含有无效路径")
                continue
            candidate = Path(item)
            if candidate.is_absolute() or any(part in {"", ".", ".."} for part in candidate.parts):
                errors.append(f"{relative_manifest} 的 tests.roots 路径无效：{item!r}")
                continue
            resolved = (child / candidate).resolve()
            try:
                resolved.relative_to(child.resolve())
            except ValueError:
                errors.append(f"{relative_manifest} 的 tests.roots 超出组件目录：{item!r}")
                continue
            if _posix_relative(root, resolved) is None:
                errors.append(f"{relative_manifest} 的 tests.roots 逃出仓库根：{item!r}")
                continue
            if resolved.is_dir():
                roots.append(resolved)
    return tuple(roots), tuple(errors)


def _iter_files(root: Path) -> tuple[Path, ...]:
    files: list[Path] = []
    if not root.is_dir():
        return ()
    for current, dirnames, filenames in root.walk():
        dirnames[:] = [name for name in dirnames if name not in SKIP_DIR_NAMES]
        for filename in filenames:
            files.append(current / filename)
    files.sort()
    return tuple(files)


def _posix_relative(root: Path, path: Path) -> str | None:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return None


def _display_path(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        relative = _posix_relative(root, path)
        if relative is not None:
            return relative
        return path.as_posix()


def _is_under_any(path: Path, parents: tuple[Path, ...]) -> bool:
    resolved = path.resolve()
    for parent in parents:
        try:
            resolved.relative_to(parent.resolve())
        except ValueError:
            continue
        return True
    return False
