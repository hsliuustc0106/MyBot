"""AG-02: other components may only use declared public interfaces."""

from __future__ import annotations

from tools.archgate.imports import ImportRef, iter_python_files, parse_python_imports
from tools.archgate.models import Component, RepoContext, Violation
from tools.archgate.paths import posix_relative


def check_ag02(context: RepoContext) -> list[Violation]:
    by_name = {
        component.manifest.name: component
        for component in context.components
        if component.manifest is not None
    }
    violations: list[Violation] = []
    for component in context.components:
        if component.manifest is None:
            continue
        for path in iter_python_files(context.files, component.directory):
            relative = posix_relative(context.root, path)
            for ref in parse_python_imports(path):
                violations.extend(
                    _check_import(
                        source=component,
                        path=relative,
                        ref=ref,
                        targets=by_name,
                    )
                )
    return violations


def _check_import(
    *,
    source: Component,
    path: str,
    ref: ImportRef,
    targets: dict[str, Component],
) -> list[Violation]:
    target_name = ref.module.split(".", maxsplit=1)[0]
    if source.manifest is None or target_name == source.manifest.name:
        return []
    target = targets.get(target_name)
    if target is None or target.manifest is None:
        return []

    interfaces = _referenced_interfaces(target_name, ref)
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
                    f"{source.manifest.name} 引用了 {target_name} 的非公开接口 "
                    f"{interface!r}（第 {ref.lineno} 行）"
                ),
            )
        )
    return violations


def _referenced_interfaces(target_name: str, ref: ImportRef) -> tuple[str, ...]:
    if ref.module == target_name:
        return ref.names
    prefix = f"{target_name}."
    if ref.module.startswith(prefix):
        return (ref.module[len(prefix) :],)
    return ()


def _is_public(interface: str, public: tuple[str, ...]) -> bool:
    return any(interface == item or interface.startswith(f"{item}.") for item in public)
