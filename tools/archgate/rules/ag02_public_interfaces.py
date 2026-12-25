"""AG-02: other components may only use declared public interfaces."""

from __future__ import annotations

from pathlib import Path

from tools.archgate.imports import ImportRef, iter_all_python_files, parse_python_imports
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


def _component_for_path(context: RepoContext, path: Path) -> Component | None:
    for component in context.components:
        if is_under(path, component.directory):
            return component
    return None
