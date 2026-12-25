"""Run AG-01 through AG-06 and collect hard-fail violations."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from tools.archgate.discover import build_context
from tools.archgate.models import Violation
from tools.archgate.rules import RULES


@dataclass(frozen=True)
class CheckResult:
    root: Path
    violations: tuple[Violation, ...]

    @property
    def ok(self) -> bool:
        return not self.violations


def check_repo(root: Path) -> CheckResult:
    context = build_context(root)
    violations: list[Violation] = []
    for rule in RULES:
        violations.extend(rule(context))
    return CheckResult(root=context.root, violations=tuple(violations))
