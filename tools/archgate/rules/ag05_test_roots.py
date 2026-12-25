"""AG-05: component tests must live under declared tests.roots."""

from __future__ import annotations

from pathlib import Path

from tools.archgate.models import Component, RepoContext, Violation
from tools.archgate.paths import REPO_TEST_ROOTS, is_under, posix_relative

_TEST_FILE_NAMES = frozenset({"conftest.py"})


def check_ag05(context: RepoContext) -> list[Violation]:
    violations: list[Violation] = []
    repo_roots = tuple((context.root / relative).resolve() for relative in REPO_TEST_ROOTS)
    for path in context.files:
        if not _is_test_file(path):
            continue
        relative = posix_relative(context.root, path)
        owner = _component_for_path(context, path)
        if owner is not None:
            if owner.manifest is None:
                continue
            if _is_under_declared_roots(context.root, owner, path):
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


def _is_under_declared_roots(root: Path, component: Component, path: Path) -> bool:
    assert component.manifest is not None
    for declared in component.manifest.test_roots:
        candidate = Path(declared)
        resolved = (
            (root / candidate).resolve()
            if not candidate.is_absolute()
            else candidate.resolve()
        )
        component_relative = (component.directory / candidate).resolve()
        if is_under(path, resolved) or is_under(path, component_relative):
            return True
    return False
