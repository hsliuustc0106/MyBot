"""AG-01: every component directory has a schema-valid component.toml."""

from __future__ import annotations

from tools.archgate.models import RepoContext, Violation
from tools.archgate.paths import posix_relative


def check_ag01(context: RepoContext) -> list[Violation]:
    violations: list[Violation] = []
    seen_names: dict[str, str] = {}
    components_dir = context.root / "components"
    if components_dir.exists() and not components_dir.is_dir():
        violations.append(
            Violation(
                rule_id="AG-01",
                path="components",
                message="components 必须是目录",
            )
        )
        return violations

    for component in context.components:
        relative_dir = posix_relative(context.root, component.directory)
        for error in component.load_errors:
            violations.append(Violation(rule_id="AG-01", path=relative_dir, message=error))
        manifest = component.manifest
        if manifest is None:
            continue
        previous = seen_names.get(manifest.name)
        if previous is not None:
            violations.append(
                Violation(
                    rule_id="AG-01",
                    path=relative_dir,
                    message=f"组件名 {manifest.name!r} 与 {previous} 重复",
                )
            )
        else:
            seen_names[manifest.name] = relative_dir
    return violations
