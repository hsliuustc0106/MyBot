"""AG-05: component tests must live under declared tests.roots."""

from __future__ import annotations

from pathlib import Path

from tools.archgate.models import Component, RepoContext, Violation
from tools.archgate.paths import REPO_TEST_ROOTS, is_under, posix_relative

_TEST_FILE_NAMES = frozenset({"conftest.py"})
_INVALID_ROOT_PARTS = frozenset({"", ".", ".."})


def check_ag05(context: RepoContext) -> list[Violation]:
    violations: list[Violation] = []
    for component in context.components:
        if component.manifest is None:
            continue
        relative = posix_relative(context.root, component.directory)
        for declared in component.manifest.test_roots:
            error = _test_root_error(component, declared)
            if error is not None:
                violations.append(
                    Violation(
                        rule_id="AG-05",
                        path=relative,
                        message=error,
                    )
                )

    repo_roots = tuple((context.root / relative).resolve() for relative in REPO_TEST_ROOTS)
    for path in context.files:
        if not _is_test_file(path):
            continue
        relative = posix_relative(context.root, path)
        owner = _component_for_path(context, path)
        if owner is not None:
            if owner.manifest is None:
                continue
            if _is_under_declared_roots(owner, path):
                continue
            violations.append(
                Violation(
                    rule_id="AG-05",
                    path=relative,
                    message=(
                        f"组件测试必须位于 {owner.manifest.name} 的 tests.roots 下"
                    ),
                )
            )
            continue
        if any(is_under(path, root) for root in repo_roots):
            continue
        violations.append(
            Violation(
                rule_id="AG-05",
                path=relative,
                message="仓库级测试必须位于 tools/ci/tests/ 或 tools/archgate/tests/",
            )
        )
    return violations


def _test_root_error(component: Component, declared: str) -> str | None:
    candidate = Path(declared)
    if candidate.is_absolute() or declared.startswith(("/", "\\")):
        return f"tests.roots 必须是组件目录内的相对路径，拒绝绝对路径 {declared!r}"
    parts = candidate.parts
    if not parts or any(part in _INVALID_ROOT_PARTS for part in parts):
        return f"tests.roots 必须是组件目录内的相对路径，拒绝 {declared!r}"
    resolved = (component.directory / candidate).resolve()
    component_dir = component.directory.resolve()
    if resolved != component_dir and not is_under(resolved, component_dir):
        return f"tests.roots 路径 {declared!r} 超出组件目录"
    if resolved == component_dir:
        return f"tests.roots 必须是组件目录内的相对路径，拒绝 {declared!r}"
    return None


def _is_test_file(path: Path) -> bool:
    name = path.name
    if name in _TEST_FILE_NAMES:
        return True
    if name.startswith("test_") and path.suffix == ".py":
        return True
    if name.endswith("_test.py"):
        return True
    if name.endswith(".test.ts") or name.endswith(".spec.ts"):
        return True
    return name.endswith(".test.js") or name.endswith(".spec.js")


def _component_for_path(context: RepoContext, path: Path) -> Component | None:
    for component in context.components:
        if is_under(path, component.directory):
            return component
    return None


def _is_under_declared_roots(component: Component, path: Path) -> bool:
    assert component.manifest is not None
    for declared in component.manifest.test_roots:
        if _test_root_error(component, declared) is not None:
            continue
        resolved = (component.directory / declared).resolve()
        if is_under(path, resolved):
            return True
    return False
