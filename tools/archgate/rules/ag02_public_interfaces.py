"""AG-02: other components may only use declared public interfaces."""

from __future__ import annotations

from pathlib import Path

from tools.archgate.imports import (
    ImportRef,
    iter_all_python_files,
    iter_python_string_literals,
    normalize_module,
    parse_python_imports,
)
from tools.archgate.models import Component, RepoContext, Violation
from tools.archgate.paths import is_under, posix_relative


def check_ag02(context: RepoContext) -> list[Violation]:
    by_name = {
        component.manifest.name: component
        for component in context.components
        if component.manifest is not None
    }
    violations: list[Violation] = []
    for path in iter_all_python_files(context.files):
        relative = posix_relative(context.root, path)
        parsed = parse_python_imports(path, context.root)
        if parsed.error is not None:
            violations.append(Violation(rule_id="AG-02", path=relative, message=parsed.error))
            continue
        source = _component_for_path(context, path)
        source_name = (
            source.manifest.name if source is not None and source.manifest is not None else relative
        )
        for ref in parsed.refs:
            violations.extend(
                _check_import(
                    source_name=source_name,
                    source_component=source,
                    path=relative,
                    ref=ref,
                    targets=by_name,
                )
            )
        violations.extend(
            _check_component_strings(
                source_name=source_name,
                source_component=source,
                path=relative,
                file_path=path,
                targets=by_name,
            )
        )
    return violations


def _check_import(
    *,
    source_name: str,
    source_component: Component | None,
    path: str,
    ref: ImportRef,
    targets: dict[str, Component],
) -> list[Violation]:
    if ref.module_escape:
        return [
            Violation(
                rule_id="AG-02",
                path=path,
                message=f"{source_name} 组件模块对象作为值流出（第 {ref.lineno} 行）",
            )
        ]
    if ref.unresolved_dynamic:
        return [
            Violation(
                rule_id="AG-02",
                path=path,
                message=(
                    f"{source_name} 使用了无法静态解析的动态导入或相对导入（第 {ref.lineno} 行）"
                ),
            )
        ]
    if not ref.module:
        return []
    target_name = ref.module.split(".", maxsplit=1)[0]
    if (
        source_component is not None
        and source_component.manifest is not None
        and target_name == source_component.manifest.name
    ):
        return []
    target = targets.get(target_name)
    if target is None or target.manifest is None:
        return []

    if ref.star:
        return [
            Violation(
                rule_id="AG-02",
                path=path,
                message=(
                    f"{source_name} 对 {target_name} 使用了 star import，"
                    f"视为引用全部非公开接口（第 {ref.lineno} 行）"
                ),
            )
        ]

    interfaces = _referenced_interfaces(target_name, ref)
    if ref.fromlist and ref.module == target_name:
        interfaces = tuple(dict.fromkeys((*interfaces, *ref.fromlist)))
    violations: list[Violation] = []
    public = target.manifest.public_interfaces
    for interface in interfaces:
        if _is_public(interface, public):
            continue
        violations.append(
            Violation(
                rule_id="AG-02",
                path=path,
                message=(
                    f"{source_name} 引用了 {target_name} 的非公开接口 "
                    f"{interface!r}（第 {ref.lineno} 行）"
                ),
            )
        )
    return violations


def _referenced_interfaces(target_name: str, ref: ImportRef) -> tuple[str, ...]:
    if ref.module == target_name:
        if ref.dynamic:
            return ()
        return ref.names
    prefix = f"{target_name}."
    if ref.module.startswith(prefix):
        return (ref.module[len(prefix) :],)
    return ()


def _is_public(interface: str, public: tuple[str, ...]) -> bool:
    return any(interface == item or interface.startswith(f"{item}.") for item in public)


def _check_component_strings(
    *,
    source_name: str,
    source_component: Component | None,
    path: str,
    file_path: Path,
    targets: dict[str, Component],
) -> list[Violation]:
    source_component_name = (
        source_component.manifest.name
        if source_component is not None and source_component.manifest is not None
        else None
    )
    violations: list[Violation] = []
    for value, lineno in iter_python_string_literals(file_path):
        hit = _component_string_target(value, targets)
        if hit is None:
            continue
        target_name, interface = hit
        if source_component_name == target_name:
            continue
        target = targets.get(target_name)
        if target is None or target.manifest is None:
            continue
        if interface and _is_public(interface, target.manifest.public_interfaces):
            continue
        violations.append(
            Violation(
                rule_id="AG-02",
                path=path,
                message=(
                    f"{source_name} 的字符串指向 {target_name} 的非公开接口 "
                    f"{interface or target_name!r}（第 {lineno} 行）"
                ),
            )
        )
    return violations


def _component_string_target(
    value: str,
    targets: dict[str, Component],
) -> tuple[str, str] | None:
    path_hit = _component_path_target(value, targets)
    if path_hit is not None:
        return path_hit
    dotted = normalize_module(_colon_name_to_dotted(value))
    if not _is_dotted_name(dotted):
        return None
    target_name, interface = dotted.split(".", maxsplit=1)
    if target_name in targets:
        return (target_name, interface)
    return None


def _colon_name_to_dotted(value: str) -> str:
    if ":" not in value:
        return value
    module, attr = value.split(":", maxsplit=1)
    if not attr:
        return module
    return f"{module}.{attr}"


def _is_dotted_name(value: str) -> bool:
    parts = value.split(".")
    if len(parts) < 2:
        return False
    return all(part.isidentifier() for part in parts)


def _component_path_target(
    value: str,
    targets: dict[str, Component],
) -> tuple[str, str] | None:
    parts = [part for part in value.replace("\\", "/").split("/") if part and part != "."]
    if "components" not in parts:
        return None
    index = parts.index("components")
    if index + 1 >= len(parts):
        return None
    target_name = parts[index + 1]
    if target_name not in targets:
        return None
    rest = parts[index + 2 :]
    if not rest:
        return (target_name, "")
    first = rest[0][:-3] if rest[0].endswith(".py") else rest[0]
    interface = ".".join((first, *rest[1:])) if rest[1:] else first
    return (target_name, interface)


def _component_for_path(context: RepoContext, path: Path) -> Component | None:
    for component in context.components:
        if is_under(path, component.directory):
            return component
    return None
