"""AG-09: warn when repository gates look weaker than the S0 baseline.

S0 keeps this rule at warning level. Findings never become hard-fail
violations and never change the archgate exit code.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path
from typing import cast

import yaml

from tools.archgate.models import RepoContext, Violation
from tools.archgate.paths import posix_relative

_HARD_RULE_NAMES = tuple(f"check_ag0{index}" for index in range(1, 9))
_BASELINE_TEST_PREFIXES = (
    "tools/archgate/tests/",
    "tools/ci/tests/",
)


def check_ag09(context: RepoContext) -> list[Violation]:
    warnings: list[Violation] = []
    warnings.extend(_snapshot_warnings(context))
    warnings.extend(_git_baseline_warnings(context))
    return warnings


def _snapshot_warnings(context: RepoContext) -> list[Violation]:
    warnings: list[Violation] = []
    rules_init = context.root / "tools" / "archgate" / "rules" / "__init__.py"
    if rules_init.is_file():
        missing = _missing_hard_rules(rules_init)
        if missing:
            warnings.append(
                Violation(
                    rule_id="AG-09",
                    path=posix_relative(context.root, rules_init),
                    message="硬失败规则未全部注册: " + ", ".join(missing),
                )
            )

    pr_workflow = context.root / ".github" / "workflows" / "pr.yml"
    if pr_workflow.is_file() and not _workflow_runs_archgate(pr_workflow):
        warnings.append(
            Violation(
                rule_id="AG-09",
                path=posix_relative(context.root, pr_workflow),
                message="PR 工作流未运行 archgate 或 tools.ci.check",
            )
        )

    catalog = context.root / "testing" / "catalog" / "cases.yaml"
    if catalog.is_file():
        warnings.extend(_quarantine_warnings(context.root, catalog))
    return warnings


def _missing_hard_rules(path: Path) -> tuple[str, ...]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return _HARD_RULE_NAMES
    registered: set[str] = set()
    for node in tree.body:
        value: ast.AST | None = None
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "RULES":
                    value = node.value
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "RULES"
        ):
            value = node.value
        if value is None:
            continue
        for child in ast.walk(value):
            if isinstance(child, ast.Name) and child.id in _HARD_RULE_NAMES:
                registered.add(child.id)
    if not registered:
        return _HARD_RULE_NAMES
    return tuple(name for name in _HARD_RULE_NAMES if name not in registered)


def _workflow_runs_archgate(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    return "tools.archgate" in text or "tools.ci.check" in text


def _quarantine_warnings(root: Path, catalog: Path) -> list[Violation]:
    relative = posix_relative(root, catalog)
    try:
        loaded: object = yaml.safe_load(catalog.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return [
            Violation(
                rule_id="AG-09",
                path=relative,
                message="无法读取用例注册表以检查隔离项",
            )
        ]
    if not isinstance(loaded, dict):
        return []
    catalog_map = cast(dict[object, object], loaded)
    raw_cases = catalog_map.get("cases")
    if not isinstance(raw_cases, list):
        return []
    case_entries = cast(list[object], raw_cases)
    warnings: list[Violation] = []
    for raw_case in case_entries:
        if not isinstance(raw_case, dict):
            continue
        case_map = cast(dict[object, object], raw_case)
        if case_map.get("status") != "quarantined":
            continue
        quarantine = case_map.get("quarantine")
        case_id = case_map.get("id")
        label = case_id if isinstance(case_id, str) else relative
        if not isinstance(quarantine, dict):
            warnings.append(
                Violation(
                    rule_id="AG-09",
                    path=relative,
                    message=f"隔离用例缺少 quarantine: {label}",
                )
            )
            continue
        quarantine_map = cast(dict[object, object], quarantine)
        issue = quarantine_map.get("issue")
        expires = quarantine_map.get("expires")
        if not isinstance(issue, str) or not issue.strip():
            warnings.append(
                Violation(
                    rule_id="AG-09",
                    path=relative,
                    message=f"隔离用例缺少 issue: {label}",
                )
            )
        if not isinstance(expires, str) or not expires.strip():
            warnings.append(
                Violation(
                    rule_id="AG-09",
                    path=relative,
                    message=f"隔离用例缺少到期日: {label}",
                )
            )
    return warnings


def _git_baseline_warnings(context: RepoContext) -> list[Violation]:
    baseline = _baseline_ref(context.root)
    if baseline is None:
        return []
    deleted = _deleted_baseline_tests(context.root, baseline)
    warnings: list[Violation] = []
    for relative in deleted:
        warnings.append(
            Violation(
                rule_id="AG-09",
                path=relative,
                message=f"相对 {baseline} 删除了基线测试文件",
            )
        )
    return warnings


def _baseline_ref(root: Path) -> str | None:
    if not (root / ".git").exists():
        return None
    for candidate in ("origin/main", "main"):
        completed = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--verify", candidate],
            check=False,
            capture_output=True,
            text=True,
        )
        if completed.returncode == 0:
            return candidate
    return None


def _deleted_baseline_tests(root: Path, baseline: str) -> tuple[str, ...]:
    completed = subprocess.run(
        ["git", "-C", str(root), "diff", "--name-status", f"{baseline}...HEAD"],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        return ()
    deleted: list[str] = []
    for line in completed.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 2 or parts[0] != "D":
            continue
        relative = parts[1]
        if relative.startswith(_BASELINE_TEST_PREFIXES) and relative.endswith(".py"):
            deleted.append(relative)
    return tuple(deleted)
