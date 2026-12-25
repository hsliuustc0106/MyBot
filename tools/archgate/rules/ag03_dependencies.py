"""AG-03: actual dependencies must be a subset of dependencies.allowed."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import cast

from tools.archgate.imports import (
    is_stdlib,
    iter_python_files,
    parse_python_imports,
    top_level_module,
)
from tools.archgate.models import Component, RepoContext, Violation
from tools.archgate.paths import posix_relative


def check_ag03(context: RepoContext) -> list[Violation]:
    component_names = {
        component.manifest.name
        for component in context.components
        if component.manifest is not None
    }
    violations: list[Violation] = []
    for component in context.components:
        if component.manifest is None:
            continue
        actual, extra = _actual_dependencies(context, component, component_names)
        violations.extend(extra)
        allowed = set(component.manifest.allowed_dependencies)
        unexpected = sorted(actual - allowed)
        relative = posix_relative(context.root, component.directory)
        for dependency in unexpected:
            violations.append(
                Violation(
                    rule_id="AG-03",
                    path=relative,
                    message=(
                        f"{component.manifest.name} 实际依赖 {dependency!r}，"
                        "但不在 dependencies.allowed 中"
                    ),
                )
            )
    return violations


def _actual_dependencies(
    context: RepoContext,
    component: Component,
    component_names: set[str],
) -> tuple[set[str], list[Violation]]:
    assert component.manifest is not None
    found: set[str] = set()
    violations: list[Violation] = []
    own_name = component.manifest.name
    for path in iter_python_files(context.files, component.directory):
        relative = posix_relative(context.root, path)
        parsed = parse_python_imports(path, context.root)
        if parsed.error is not None:
            violations.append(Violation(rule_id="AG-03", path=relative, message=parsed.error))
            continue
        for ref in parsed.refs:
            if ref.module_escape:
                continue
            if ref.unresolved_dynamic:
                violations.append(
                    Violation(
                        rule_id="AG-03",
                        path=relative,
                        message=(
                            f"{own_name} 使用了无法静态解析的动态导入或相对导入"
                            f"（第 {ref.lineno} 行）"
                        ),
                    )
                )
                continue
            if not ref.module:
                continue
            top = top_level_module(ref.module)
            if top in {own_name, "components"} or is_stdlib(ref.module):
                continue
            if top in component_names or top:
                found.add(top)
    declared, pyproject_error = _pyproject_dependencies(component.directory / "pyproject.toml")
    if pyproject_error is not None:
        violations.append(
            Violation(
                rule_id="AG-03",
                path=posix_relative(context.root, component.directory / "pyproject.toml"),
                message=pyproject_error,
            )
        )
    found.update(declared)
    found.discard(own_name)
    return found, violations


def _pyproject_dependencies(path: Path) -> tuple[set[str], str | None]:
    if not path.is_file():
        return set(), None
    try:
        with path.open("rb") as handle:
            loaded = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        return set(), f"无法解析 pyproject.toml: {exc}"
    except OSError as exc:
        return set(), f"无法读取 pyproject.toml: {exc}"

    data = cast(dict[str, object], loaded)
    names: set[str] = set()
    project = data.get("project")
    if isinstance(project, dict):
        project_table = cast(dict[str, object], project)
        names.update(_requirement_names(project_table.get("dependencies")))
    groups = data.get("dependency-groups")
    if isinstance(groups, dict):
        group_table = cast(dict[str, object], groups)
        for value in group_table.values():
            names.update(_requirement_names(value))
    return names, None


def _requirement_names(value: object) -> set[str]:
    if not isinstance(value, list):
        return set()
    names: set[str] = set()
    for item in cast(list[object], value):
        if not isinstance(item, str):
            continue
        token = item.strip().split(";", maxsplit=1)[0].strip()
        for separator in ("[", "=", ">", "<", "!", "~", " "):
            token = token.split(separator, maxsplit=1)[0]
        name = token.strip()
        if name:
            names.add(name)
    return names
