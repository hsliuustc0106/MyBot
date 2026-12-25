"""Detect gate-weakening changes between a trusted base tree and a PR head tree."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import tomllib
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

PROTECTED_DIR_PREFIXES: tuple[str, ...] = (
    ".github/",
    "tools/ci/",
    "tools/archgate/",
    "testing/",
)
SKIP_MARK_NAMES: frozenset[str] = frozenset({"skip", "skipif", "xfail"})
SOFT_FAIL_NEEDLES: tuple[str, ...] = (
    "continue-on-error",
    "|| true",
    "|| :",
    "set +e",
    "set +o errexit",
    "|| exit 0",
)
SKIP_DIR_NAMES: frozenset[str] = frozenset(
    {".git", ".venv", ".ruff_cache", ".pytest_cache", "__pycache__", "node_modules"}
)


@dataclass(frozen=True)
class Finding:
    rule: str
    detail: str


@dataclass(frozen=True)
class WeakenReport:
    touched_protected_paths: tuple[str, ...]
    findings: tuple[Finding, ...]
    skipped: bool

    @property
    def failed(self) -> bool:
        return bool(self.findings)


def is_protected_path(relative_path: str) -> bool:
    posix = relative_path.replace("\\", "/")
    if posix == "pyproject.toml":
        return True
    if posix.startswith("docs/adr/0007-"):
        return True
    for prefix in PROTECTED_DIR_PREFIXES:
        directory = prefix.rstrip("/")
        if posix == directory or posix.startswith(prefix):
            return True
    return False


def compare_trees(base: Path, head: Path) -> WeakenReport:
    base_root = base.resolve()
    head_root = head.resolve()
    touched = tuple(protected_paths_touched(base_root, head_root))
    if not touched:
        return WeakenReport(touched_protected_paths=(), findings=(), skipped=True)

    findings: list[Finding] = []
    findings.extend(_check_collected_tests(base_root, head_root))
    findings.extend(_check_skip_markers(base_root, head_root))
    findings.extend(_check_workflow_soft_fail(head_root))
    findings.extend(_check_pyright_strict(head_root))
    findings.extend(_check_ruff_rules(base_root, head_root))
    findings.extend(_check_required_jobs(base_root, head_root))
    findings.extend(_check_pytest_testpaths(base_root, head_root))
    return WeakenReport(
        touched_protected_paths=touched,
        findings=tuple(findings),
        skipped=False,
    )


def format_report(report: WeakenReport) -> str:
    lines = ["repo-guard 削弱检测报告"]
    if report.skipped:
        lines.append("未触及保护路径，跳过削弱规则。")
        lines.append("结果：通过")
        return "\n".join(lines)

    lines.append("触及的保护路径：")
    for path in report.touched_protected_paths:
        lines.append(f"- {path}")
    if not report.findings:
        lines.append("未发现削弱。加强门禁的变更可以通过。")
        lines.append("结果：通过")
        return "\n".join(lines)

    lines.append("发现问题：")
    for finding in report.findings:
        lines.append(f"- [{finding.rule}] {finding.detail}")
    lines.append("结果：失败")
    return "\n".join(lines)


def protected_paths_touched(base: Path, head: Path) -> list[str]:
    base_files = _relative_files(base)
    head_files = _relative_files(head)
    touched: set[str] = set()
    for relative in sorted(set(base_files) | set(head_files)):
        if not is_protected_path(relative):
            continue
        base_path = base_files.get(relative)
        head_path = head_files.get(relative)
        if base_path is None or head_path is None:
            touched.add(relative)
            continue
        if base_path.read_bytes() != head_path.read_bytes():
            touched.add(relative)
    return sorted(touched)


def collect_test_node_ids(repo_root: Path) -> tuple[frozenset[str], str | None]:
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "--override-ini",
            "addopts=",
            "-p",
            "no:cacheprovider",
        ],
        cwd=repo_root,
        check=False,
        capture_output=True,
        text=True,
    )
    output = f"{completed.stdout}\n{completed.stderr}"
    if completed.returncode not in {0, 5}:
        return frozenset(), output.strip() or f"pytest 收集失败，退出码 {completed.returncode}"
    node_ids = frozenset(
        line.strip()
        for line in completed.stdout.splitlines()
        if "::" in line and not line.strip().startswith("=")
    )
    return node_ids, None


def collect_skip_markers(repo_root: Path) -> Counter[tuple[str, str]]:
    counts: Counter[tuple[str, str]] = Counter()
    for path in _iter_python_files(repo_root):
        relative = path.relative_to(repo_root).as_posix()
        if not _is_test_file(relative):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
        except (OSError, SyntaxError, UnicodeDecodeError):
            counts[(relative, "unreadable")] += 1
            continue
        for marker in _markers_in_tree(tree):
            counts[(relative, marker)] += 1
    return counts


def workflow_job_display_names(repo_root: Path) -> dict[str, str]:
    jobs: dict[str, str] = {}
    for path in _workflow_files(repo_root):
        relative = path.relative_to(repo_root).as_posix()
        parsed = _parse_workflow_jobs(path.read_text(encoding="utf-8"))
        for job_id, display_name in parsed.items():
            jobs[f"{relative}:{job_id}"] = display_name
    return jobs


def _check_collected_tests(base: Path, head: Path) -> list[Finding]:
    base_ids, base_error = collect_test_node_ids(base)
    head_ids, head_error = collect_test_node_ids(head)
    findings: list[Finding] = []
    if base_error is not None:
        findings.append(Finding("collected-tests", f"main 收集测试失败：{base_error}"))
        return findings
    if head_error is not None:
        findings.append(Finding("collected-tests", f"PR 收集测试失败：{head_error}"))
        return findings
    if len(head_ids) < len(base_ids):
        findings.append(
            Finding(
                "collected-tests",
                "收集到的测试数量少于 main："
                f"main={len(base_ids)}，PR={len(head_ids)}",
            )
        )
    return findings


def _check_skip_markers(base: Path, head: Path) -> list[Finding]:
    base_counts = collect_skip_markers(base)
    head_counts = collect_skip_markers(head)
    findings: list[Finding] = []
    for key, head_count in sorted(head_counts.items()):
        base_count = base_counts.get(key, 0)
        if head_count > base_count:
            relative, marker = key
            findings.append(
                Finding(
                    "skip-markers",
                    f"新增 {marker} 标记：{relative}（main={base_count}，PR={head_count}）",
                )
            )
    return findings


def _check_workflow_soft_fail(head: Path) -> list[Finding]:
    findings: list[Finding] = []
    for path in _workflow_files(head):
        relative = path.relative_to(head).as_posix()
        text = path.read_text(encoding="utf-8")
        for needle in SOFT_FAIL_NEEDLES:
            if needle in text:
                findings.append(
                    Finding(
                        "workflow-soft-fail",
                        f"工作流含软失败写法 `{needle}`：{relative}",
                    )
                )
    return findings


def _check_pyright_strict(head: Path) -> list[Finding]:
    mode = _pyright_mode(head)
    if mode != "strict":
        shown = mode if mode is not None else "未设置"
        return [
            Finding(
                "pyright-strict",
                f"pyright 不再是 strict（当前：{shown}）",
            )
        ]
    return []


def _check_ruff_rules(base: Path, head: Path) -> list[Finding]:
    base_cfg = _ruff_lint_config(base)
    head_cfg = _ruff_lint_config(head)
    findings: list[Finding] = []
    removed = sorted(base_cfg.select - head_cfg.select)
    if removed:
        findings.append(
            Finding("ruff-rules", "删除了 ruff 规则：" + ", ".join(removed))
        )
    new_ignores = sorted(head_cfg.ignore - base_cfg.ignore)
    if new_ignores:
        findings.append(
            Finding("ruff-rules", "新增 ruff ignore：" + ", ".join(new_ignores))
        )
    new_extend = sorted(head_cfg.extend_ignore - base_cfg.extend_ignore)
    if new_extend:
        findings.append(
            Finding("ruff-rules", "新增 ruff extend-ignore：" + ", ".join(new_extend))
        )
    for pattern, rules in sorted(head_cfg.per_file_ignores.items()):
        previous = base_cfg.per_file_ignores.get(pattern, frozenset())
        added = sorted(rules - previous)
        if added:
            findings.append(
                Finding(
                    "ruff-rules",
                    f"新增 per-file-ignores {pattern}：{', '.join(added)}",
                )
            )
    return findings


def _check_required_jobs(base: Path, head: Path) -> list[Finding]:
    base_jobs = workflow_job_display_names(base)
    head_names = set(workflow_job_display_names(head).values())
    findings: list[Finding] = []
    for key, display_name in sorted(base_jobs.items()):
        if display_name not in head_names:
            findings.append(
                Finding(
                    "required-jobs",
                    f"必过作业被删除或重命名：{display_name}（来自 {key}）",
                )
            )
    return findings


def _check_pytest_testpaths(base: Path, head: Path) -> list[Finding]:
    base_paths = _pytest_testpaths(base)
    head_paths = _pytest_testpaths(head)
    missing = [path for path in base_paths if path not in head_paths]
    if missing:
        return [
            Finding(
                "pytest-testpaths",
                "pytest testpaths 被收窄，缺少：" + ", ".join(missing),
            )
        ]
    return []


def _relative_files(root: Path) -> dict[str, Path]:
    files: dict[str, Path] = {}
    if not root.is_dir():
        return files
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIR_NAMES for part in path.parts):
            continue
        files[path.relative_to(root).as_posix()] = path
    return files


def _iter_python_files(root: Path) -> Iterable[Path]:
    for path in root.rglob("*.py"):
        if any(part in SKIP_DIR_NAMES for part in path.parts):
            continue
        if path.is_file():
            yield path


def _is_test_file(relative: str) -> bool:
    name = Path(relative).name
    return name.startswith("test_") or name.endswith("_test.py")


def _markers_in_tree(tree: ast.AST) -> list[str]:
    found: list[str] = []
    for node in ast.walk(tree):
        marker = _marker_name(node)
        if marker is not None:
            found.append(marker)
    return found


def _marker_name(node: ast.AST) -> str | None:
    target: ast.AST = node
    if isinstance(node, ast.Call):
        target = node.func
    parts = _attribute_parts(target)
    if len(parts) >= 2 and parts[-2] == "mark" and parts[-1] in SKIP_MARK_NAMES:
        return parts[-1]
    if (
        len(parts) >= 3
        and parts[-3] == "pytest"
        and parts[-2] == "mark"
        and parts[-1] in SKIP_MARK_NAMES
    ):
        return parts[-1]
    return None


def _attribute_parts(node: ast.AST) -> list[str]:
    parts: list[str] = []
    current: ast.AST = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if isinstance(current, ast.Name):
        parts.append(current.id)
        parts.reverse()
        return parts
    return []


def _workflow_files(repo_root: Path) -> list[Path]:
    directory = repo_root / ".github" / "workflows"
    if not directory.is_dir():
        return []
    files = [
        path
        for path in sorted(directory.iterdir())
        if path.is_file() and path.suffix in {".yml", ".yaml"}
    ]
    return files


def _parse_workflow_jobs(text: str) -> dict[str, str]:
    jobs: dict[str, str] = {}
    in_jobs = False
    current_job: str | None = None
    current_name: str | None = None
    job_indent: int | None = None

    def flush() -> None:
        nonlocal current_job, current_name
        if current_job is not None:
            jobs[current_job] = current_name if current_name is not None else current_job
        current_job = None
        current_name = None

    for raw_line in text.splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        stripped = raw_line.strip()
        if indent == 0:
            flush()
            in_jobs = stripped == "jobs:"
            job_indent = None
            continue
        if not in_jobs:
            continue
        if stripped.endswith(":") and stripped.count(":") == 1:
            key = stripped[:-1].strip()
            if job_indent is None:
                job_indent = indent
            if indent == job_indent and key:
                flush()
                current_job = key
                current_name = None
                continue
        if current_job is not None and stripped.startswith("name:"):
            current_name = _strip_yaml_scalar(stripped[len("name:") :].strip())
    flush()
    return jobs


def _strip_yaml_scalar(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        return value[1:-1]
    return value


def _load_toml(path: Path) -> dict[str, object]:
    if not path.is_file():
        return {}
    with path.open("rb") as handle:
        loaded = tomllib.load(handle)
    return _as_dict(loaded)


def _as_dict(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, object] = {}
    mapping = cast(dict[object, object], value)
    for key, item in mapping.items():
        if isinstance(key, str):
            result[key] = item
    return result


def _as_str_list(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        items: list[str] = []
        sequence = cast(Sequence[object], value)
        for item in sequence:
            if isinstance(item, str):
                items.append(item)
        return items
    return []


def _tool_table(repo_root: Path) -> dict[str, object]:
    data = _load_toml(repo_root / "pyproject.toml")
    return _as_dict(data.get("tool"))


def _pyright_mode(repo_root: Path) -> str | None:
    pyrightconfig = repo_root / "pyrightconfig.json"
    if pyrightconfig.is_file():
        loaded = json.loads(pyrightconfig.read_text(encoding="utf-8"))
        mode = _as_dict(loaded).get("typeCheckingMode")
        if isinstance(mode, str):
            return mode
    table = _as_dict(_tool_table(repo_root).get("pyright"))
    mode_value = table.get("typeCheckingMode")
    if isinstance(mode_value, str):
        return mode_value
    return None


@dataclass(frozen=True)
class _RuffLintConfig:
    select: frozenset[str]
    ignore: frozenset[str]
    extend_ignore: frozenset[str]
    per_file_ignores: Mapping[str, frozenset[str]]


def _ruff_lint_config(repo_root: Path) -> _RuffLintConfig:
    ruff = _as_dict(_tool_table(repo_root).get("ruff"))
    lint = _as_dict(ruff.get("lint"))
    select = frozenset(_as_str_list(lint.get("select", ruff.get("select"))))
    ignore = frozenset(_as_str_list(lint.get("ignore", ruff.get("ignore"))))
    extend_ignore = frozenset(
        _as_str_list(lint.get("extend-ignore", ruff.get("extend-ignore")))
    )
    per_file_raw = lint.get("per-file-ignores", ruff.get("per-file-ignores"))
    per_file: dict[str, frozenset[str]] = {}
    for pattern, rules in _as_dict(per_file_raw).items():
        per_file[pattern] = frozenset(_as_str_list(rules))
    return _RuffLintConfig(
        select=select,
        ignore=ignore,
        extend_ignore=extend_ignore,
        per_file_ignores=per_file,
    )


def _pytest_testpaths(repo_root: Path) -> tuple[str, ...]:
    pytest_table = _as_dict(_tool_table(repo_root).get("pytest"))
    ini_options = _as_dict(pytest_table.get("ini_options"))
    return tuple(_as_str_list(ini_options.get("testpaths")))
