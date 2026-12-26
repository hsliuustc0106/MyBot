"""Detect gate-weakening changes between a trusted base tree and a PR head tree."""

from __future__ import annotations

import ast
import configparser
import fnmatch
import io
import json
import re
import shlex
import shutil
import subprocess
import sys
import tokenize
import tomllib
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

from tools.ci.yaml_load import (
    as_list,
    as_mapping,
    as_optional_str,
    is_truthy,
    load_yaml_mapping,
)

PROTECTED_DIR_PREFIXES: tuple[str, ...] = (
    ".github/",
    "tools/ci/",
    "tools/archgate/",
    "testing/",
)
PROTECTED_ROOT_FILES: frozenset[str] = frozenset(
    {
        "pyproject.toml",
        "pytest.ini",
        ".pytest.ini",
        "pytest.toml",
        ".pytest.toml",
        "tox.ini",
        "setup.cfg",
        "ruff.toml",
        ".ruff.toml",
        "pyrightconfig.json",
        ".pre-commit-config.yaml",
        ".gitignore",
        ".ignore",
    }
)
PROTECTED_ANY_PATH_NAMES: frozenset[str] = frozenset(
    {
        "ruff.toml",
        ".ruff.toml",
        "pyrightconfig.json",
        "pytest.ini",
        ".pytest.ini",
        "pytest.toml",
        ".pytest.toml",
        "tox.ini",
        "setup.cfg",
        "conftest.py",
        "pyproject.toml",
        ".gitignore",
        ".ignore",
    }
)
PYTEST_CONFIG_FILE_NAMES: frozenset[str] = frozenset(
    {
        "pytest.toml",
        ".pytest.toml",
        "pytest.ini",
        ".pytest.ini",
        "tox.ini",
        "setup.cfg",
    }
)
PYTEST_CONFIG_PRECEDENCE: tuple[str, ...] = (
    "pytest.toml",
    ".pytest.toml",
    "pytest.ini",
    ".pytest.ini",
    "pyproject.toml",
    "tox.ini",
    "setup.cfg",
)
PYRIGHT_DOWNGRADE_VALUES: frozenset[str] = frozenset(
    {"false", "none", "warning", "information", "hint"}
)
PYRIGHT_FILE_COMMENT_RE = re.compile(
    r"^\s*#\s*pyright:\s*(.*?)\s*$",
    re.IGNORECASE,
)
PYRIGHT_MODE_DOWNGRADES: frozenset[str] = frozenset({"basic", "standard", "off"})
PYRIGHT_RULE_OK_VALUES: frozenset[str] = frozenset({"true", "error"})
TYPE_IGNORE_RE = re.compile(r"#\s*type:\s*ignore\b")
PYRIGHT_IGNORE_RE = re.compile(r"#\s*pyright:\s*ignore\b")
RUFF_NOQA_RE = re.compile(
    r"#\s*(?:(?:ruff|flake8)\s*:\s*)?(?i:noqa)\b",
)
SKIP_MARK_NAMES: frozenset[str] = frozenset({"skip", "skipif", "skipunless", "xfail"})
SKIP_DIR_NAMES: frozenset[str] = frozenset(
    {".git", ".venv", ".ruff_cache", ".pytest_cache", "__pycache__", "node_modules"}
)
REMOVED_TESTS_FILE = "tools/ci/removed-tests.txt"
PYTEST_SCOPE_KEYS: tuple[str, ...] = (
    "norecursedirs",
    "python_files",
    "python_classes",
    "python_functions",
)
CONFTEST_HOOK_NAMES: frozenset[str] = frozenset(
    {
        "collect_ignore",
        "collect_ignore_glob",
        "pytest_collection_modifyitems",
        "pytest_ignore_collect",
        "pytest_collection_finish",
        "pytest_configure",
    }
)
SHELL_SOFT_FAIL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("set +e", re.compile(r"(^|[;&|\n])\s*set\s+\+e\b")),
    ("set +o errexit", re.compile(r"(^|[;&|\n])\s*set\s+\+o\s+errexit\b")),
    ("|| true", re.compile(r"\|\|\s*true\b")),
    ("|| :", re.compile(r"\|\|\s*:")),
    ("|| echo", re.compile(r"\|\|\s*echo\b")),
    ("; true", re.compile(r";\s*true\b")),
    ("|| exit 0", re.compile(r"\|\|\s*exit\s+0\b")),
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
    notes: tuple[str, ...] = ()

    @property
    def failed(self) -> bool:
        return bool(self.findings)


@dataclass(frozen=True)
class WorkflowStep:
    key: str
    name: str | None
    if_value: str | None
    continue_on_error: bool
    run: str | None
    uses: str | None
    with_values: tuple[tuple[str, str], ...]
    working_directory: str | None


@dataclass(frozen=True)
class WorkflowJob:
    workflow: str
    job_id: str
    display_name: str
    if_value: str | None
    continue_on_error: bool
    steps: tuple[WorkflowStep, ...]


def is_protected_path(relative_path: str) -> bool:
    posix = relative_path.replace("\\", "/")
    name = Path(posix).name
    if posix in PROTECTED_ROOT_FILES:
        return True
    if name in PROTECTED_ANY_PATH_NAMES:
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
    parse_findings, parse_notes = _check_unparseable_configs(base_root, head_root)
    findings.extend(parse_findings)
    findings.extend(_check_collected_tests(base_root, head_root))
    findings.extend(_check_removed_tests_list(base_root, head_root))
    findings.extend(_check_pytest_ini_options_removed(base_root, head_root))
    findings.extend(_check_pytest_filter_args(base_root, head_root))
    findings.extend(_check_conftest_hooks(base_root, head_root))
    findings.extend(_check_skip_markers(base_root, head_root))
    findings.extend(_check_workflow_soft_fail(head_root))
    findings.extend(_check_required_job_integrity(base_root, head_root))
    findings.extend(_check_repo_guard_equality(base_root, head_root))
    findings.extend(_check_repo_guard_security(head_root))
    findings.extend(_check_nested_tool_configs(base_root, head_root))
    findings.extend(_check_pyright_strict(head_root))
    findings.extend(_check_pyright_scope(base_root, head_root))
    findings.extend(_check_pyright_downgrades(base_root, head_root))
    findings.extend(_check_ruff_rules(base_root, head_root))
    findings.extend(_check_ruff_lint_file_set(base_root, head_root))
    findings.extend(_check_pyright_file_set(base_root, head_root))
    findings.extend(_check_pytest_config_files(base_root, head_root))
    findings.extend(_check_pytest_scope_keys(base_root, head_root))
    findings.extend(_check_git_excludes(base_root, head_root))
    findings.extend(_check_ignore_files(base_root, head_root))
    findings.extend(_check_symlinks(base_root, head_root))
    findings.extend(_check_required_jobs(base_root, head_root))
    findings.extend(_check_shadow_required_checks(base_root, head_root))
    findings.extend(_check_pytest_testpaths(base_root, head_root))
    findings.extend(_check_comment_ban_gate(base_root, head_root))
    findings.extend(_check_md_guard_gate(base_root, head_root))
    findings.extend(_check_import_guard_gate(base_root, head_root))
    return WeakenReport(
        touched_protected_paths=touched,
        findings=tuple(findings),
        skipped=False,
        notes=tuple(parse_notes),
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
    if report.notes:
        lines.append("说明：")
        for note in report.notes:
            lines.append(f"- {note}")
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
    for relative in (".git/info/exclude",):
        base_path = base / relative
        head_path = head / relative
        base_exists = base_path.is_file()
        head_exists = head_path.is_file()
        if base_exists != head_exists or (
            base_exists and head_exists and base_path.read_bytes() != head_path.read_bytes()
        ):
            touched.add(relative)
    if _git_excludes_file(base) != _git_excludes_file(head):
        touched.add("core.excludesFile")
    if _symlink_map(base) != _symlink_map(head):
        touched.add("symlink")
    return sorted(touched)


_VALUE_TAKING_SHORT_OPTION_CHARS: frozenset[str] = frozenset("rWocpkm")
_DEFAULT_PYTHON_FILES: tuple[str, ...] = ("test_*.py", "*_test.py")
_DEFAULT_PYTHON_CLASSES: tuple[str, ...] = ("Test*",)
_DEFAULT_PYTHON_FUNCTIONS: tuple[str, ...] = ("test*",)
_DEFAULT_NORECURSEDIRS: tuple[str, ...] = (
    "*.egg",
    ".*",
    "_darcs",
    "build",
    "CVS",
    "dist",
    "node_modules",
    "venv",
    "{arch}",
)
_UNITTEST_TESTCASE_NAMES: frozenset[str] = frozenset({"TestCase", "IsolatedAsyncioTestCase"})


@dataclass(frozen=True)
class _StaticPytestCollectConfig:
    testpaths: tuple[str, ...]
    python_files: tuple[str, ...]
    python_classes: tuple[str, ...]
    python_functions: tuple[str, ...]
    norecursedirs: tuple[str, ...]


def collect_test_node_ids(repo_root: Path) -> tuple[frozenset[str], str | None]:
    """静态解析测试源码收集 node id，不 import、不执行树中的代码。"""
    try:
        root = repo_root.resolve()
    except OSError as exc:
        return frozenset(), f"无法解析仓库根目录：{exc}"
    if not root.is_dir():
        return frozenset(), "仓库根目录不存在"
    config, config_error = _static_pytest_collect_config(root)
    if config_error is not None or config is None:
        return frozenset(), config_error or "无法读取 pytest 收集配置"
    test_files, files_error = _iter_static_test_files(root, config)
    if files_error is not None:
        return frozenset(), files_error
    node_ids: set[str] = set()
    for path in test_files:
        relative = path.relative_to(root).as_posix()
        file_ids, file_error = _collect_node_ids_from_test_file(path, relative, root, config)
        if file_error is not None:
            return frozenset(), file_error
        node_ids.update(file_ids)
    return frozenset(node_ids), None


_UNRESOLVED = object()


def _static_pytest_collect_config(
    repo_root: Path,
) -> tuple[_StaticPytestCollectConfig | None, str | None]:
    parse_error = _pytest_collect_config_parse_error(repo_root)
    if parse_error is not None:
        return None, parse_error
    try:
        section = _pytest_ini_section(repo_root) or {}
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, configparser.Error) as exc:
        return None, f"无法读取 pytest 收集配置：{type(exc).__name__}: {exc}"
    testpaths = _split_pytest_option(section.get("testpaths", ""))
    python_files = _union_patterns(
        _DEFAULT_PYTHON_FILES, _split_pytest_option(section.get("python_files", ""))
    )
    python_classes = _union_patterns(
        _DEFAULT_PYTHON_CLASSES, _split_pytest_option(section.get("python_classes", ""))
    )
    python_functions = _union_patterns(
        _DEFAULT_PYTHON_FUNCTIONS, _split_pytest_option(section.get("python_functions", ""))
    )
    norecursedirs = _union_patterns(
        _DEFAULT_NORECURSEDIRS, _split_pytest_option(section.get("norecursedirs", ""))
    )
    return (
        _StaticPytestCollectConfig(
            testpaths=testpaths,
            python_files=python_files,
            python_classes=python_classes,
            python_functions=python_functions,
            norecursedirs=norecursedirs,
        ),
        None,
    )


def _pytest_collect_config_parse_error(repo_root: Path) -> str | None:
    pyproject = repo_root / "pyproject.toml"
    if pyproject.is_file():
        _loaded, error = _try_load_toml(pyproject)
        if error is not None:
            return f"pyproject.toml 无法解析：{error}"
    for name in ("pytest.toml", ".pytest.toml"):
        path = repo_root / name
        if not path.is_file():
            continue
        _loaded, error = _try_load_toml(path)
        if error is not None:
            return f"{name} 无法解析：{error}"
    ini_files = (
        ("pytest.ini", "pytest"),
        (".pytest.ini", "pytest"),
        ("tox.ini", "pytest"),
        ("setup.cfg", "tool:pytest"),
    )
    for name, _section in ini_files:
        path = repo_root / name
        if not path.is_file():
            continue
        parser = configparser.ConfigParser()
        try:
            parser.read(path, encoding="utf-8")
        except (configparser.Error, OSError, UnicodeDecodeError) as exc:
            return f"{name} 无法解析：{type(exc).__name__}: {exc}"
    return None


def _split_pytest_option(raw: str) -> tuple[str, ...]:
    return tuple(part for part in raw.replace("\n", " ").split() if part)


def _union_patterns(defaults: tuple[str, ...], configured: tuple[str, ...]) -> tuple[str, ...]:
    seen: list[str] = []
    for pattern in (*defaults, *configured):
        if pattern not in seen:
            seen.append(pattern)
    return tuple(seen)


def _iter_static_test_files(
    repo_root: Path, config: _StaticPytestCollectConfig
) -> tuple[tuple[Path, ...], str | None]:
    search_roots, roots_error = _static_collection_roots(repo_root, config)
    if roots_error is not None:
        return (), roots_error
    found: list[Path] = []
    seen: set[Path] = set()
    for search_root in search_roots:
        files, error = _walk_static_test_files(repo_root, search_root, config)
        if error is not None:
            return (), error
        for path in files:
            if path in seen:
                continue
            seen.add(path)
            found.append(path)
    found.sort(key=lambda item: item.relative_to(repo_root).as_posix())
    return tuple(found), None


def _static_collection_roots(
    repo_root: Path, config: _StaticPytestCollectConfig
) -> tuple[tuple[Path, ...], str | None]:
    if not config.testpaths:
        return (repo_root,), None
    roots: list[Path] = []
    for raw in config.testpaths:
        candidate = Path(raw)
        if candidate.is_absolute() or ".." in candidate.parts:
            return (), f"pytest testpaths 逃出仓库树：{raw}"
        path = repo_root / candidate
        escape_error = _symlink_escape_error(repo_root, path, raw)
        if escape_error is not None:
            return (), escape_error
        if not path.exists():
            return (), f"pytest testpaths 不存在：{raw}"
        roots.append(path)
    return tuple(roots), None


def _walk_static_test_files(
    repo_root: Path, search_root: Path, config: _StaticPytestCollectConfig
) -> tuple[tuple[Path, ...], str | None]:
    if search_root.is_file() or search_root.is_symlink():
        relative = _relative_under_root(repo_root, search_root)
        if relative is None:
            return (), f"测试路径逃出仓库树：{search_root}"
        if search_root.is_symlink():
            escape_error = _symlink_escape_error(repo_root, search_root, relative)
            if escape_error is not None:
                return (), escape_error
            if search_root.is_dir():
                return (), f"测试目录是符号链接：{relative}"
        if search_root.is_file() and _matches_any_pattern(search_root.name, config.python_files):
            return (search_root,), None
        if search_root.is_file():
            return (), None
    if not search_root.is_dir():
        return (), f"无法读取测试路径：{search_root}"
    found: list[Path] = []
    stack = [search_root]
    visited: set[Path] = set()
    try:
        visited.add(search_root.resolve())
    except OSError as exc:
        return (), f"无法解析测试路径：{exc}"
    while stack:
        current = stack.pop()
        try:
            entries = sorted(current.iterdir(), key=lambda item: item.name)
        except OSError as exc:
            relative = _relative_under_root(repo_root, current) or current.as_posix()
            return (), f"无法列出测试目录 {relative}：{exc}"
        for entry in entries:
            relative = _relative_under_root(repo_root, entry)
            if relative is None:
                return (), f"测试路径逃出仓库树：{entry}"
            if entry.is_symlink():
                escape_error = _symlink_escape_error(repo_root, entry, relative)
                if escape_error is not None:
                    return (), escape_error
                if not entry.exists():
                    return (), f"无法读取符号链接：{relative}"
                if entry.is_dir():
                    return (), f"测试目录是符号链接：{relative}"
            if entry.is_dir():
                if _should_skip_collection_dir(entry.name, config.norecursedirs):
                    continue
                try:
                    resolved = entry.resolve()
                except OSError as exc:
                    return (), f"无法解析测试目录 {relative}：{exc}"
                if resolved in visited:
                    return (), f"测试目录遍历出现循环：{relative}"
                visited.add(resolved)
                stack.append(entry)
                continue
            if not entry.is_file():
                continue
            if _matches_any_pattern(entry.name, config.python_files):
                found.append(entry)
    return tuple(found), None


def _should_skip_collection_dir(name: str, norecursedirs: tuple[str, ...]) -> bool:
    if name in SKIP_DIR_NAMES:
        return True
    return _matches_any_pattern(name, norecursedirs)


def _matches_any_pattern(name: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatch(name, pattern) for pattern in patterns)


def _relative_under_root(repo_root: Path, path: Path) -> str | None:
    try:
        return path.relative_to(repo_root).as_posix()
    except ValueError:
        try:
            return path.resolve().relative_to(repo_root).as_posix()
        except (OSError, ValueError):
            return None


def _symlink_escape_error(repo_root: Path, path: Path, relative: str) -> str | None:
    if not path.is_symlink() and not _has_symlink_parent(repo_root, path):
        return None
    try:
        resolved = path.resolve()
        resolved.relative_to(repo_root)
    except (OSError, ValueError):
        return f"符号链接逃出仓库树：{relative}"
    return None


def _has_symlink_parent(repo_root: Path, path: Path) -> bool:
    current = path
    root = repo_root
    while current != root and current != current.parent:
        if current.is_symlink():
            return True
        current = current.parent
    return False


def _collect_node_ids_from_test_file(
    path: Path,
    relative: str,
    repo_root: Path,
    config: _StaticPytestCollectConfig,
) -> tuple[frozenset[str], str | None]:
    escape_error = _symlink_escape_error(repo_root, path, relative)
    if escape_error is not None:
        return frozenset(), escape_error
    tree, parse_error = _parse_python_file(path, relative)
    if parse_error is not None or tree is None:
        return frozenset(), parse_error or f"测试文件无法解析 {relative}"
    collector = _StaticTestCollector(repo_root, path, relative, config)
    return collector.collect_module(tree)


def _parse_python_file(path: Path, relative: str) -> tuple[ast.Module | None, str | None]:
    try:
        source = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return None, f"测试文件不是 UTF-8：{relative}"
    except OSError as exc:
        return None, f"无法读取测试文件 {relative}：{exc}"
    try:
        parsed = ast.parse(source, filename=relative)
    except SyntaxError as exc:
        detail = exc.msg or "syntax error"
        return None, f"测试文件无法解析 {relative}：{detail}"
    return parsed, None


class _StaticTestCollector:
    def __init__(
        self,
        repo_root: Path,
        file_path: Path,
        relative: str,
        config: _StaticPytestCollectConfig,
    ) -> None:
        self.repo_root = repo_root
        self.file_path = file_path
        self.relative = relative
        self.config = config
        self.aliases: frozenset[str] = frozenset()
        self.unittest_modules: frozenset[str] = frozenset()
        self.testcase_classes: frozenset[str] = frozenset()
        self.import_cache: dict[Path, dict[str, object]] = {}

    def collect_module(self, tree: ast.Module) -> tuple[frozenset[str], str | None]:
        self.aliases, self.unittest_modules = _unittest_bindings(tree)
        self.testcase_classes = _unittest_subclass_names(tree, self.aliases, self.unittest_modules)
        env = _StaticEvalEnv(
            repo_root=self.repo_root,
            file_path=self.file_path,
            bindings={"__file__": str(self.file_path)},
            functions={},
            collector=self,
        )
        live_functions: dict[str, set[str]] = {}
        live_classes: dict[str, set[str]] = {}
        module_enabled = True
        for stmt in tree.body:
            bind_error = self._bind_statement(stmt, env)
            if bind_error is not None:
                return frozenset(), bind_error
            if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
                live_classes.pop(stmt.name, None)
                if _matches_any_pattern(stmt.name, self.config.python_functions):
                    ids, error = self._node_ids_for_function(stmt, stmt.name, env)
                    if error is not None:
                        return frozenset(), error
                    live_functions[stmt.name] = ids
                else:
                    live_functions.pop(stmt.name, None)
                continue
            if isinstance(stmt, ast.ClassDef):
                live_functions.pop(stmt.name, None)
                ids, error = self._collect_class(stmt, stmt.name, env)
                if error is not None:
                    return frozenset(), error
                live_classes[stmt.name] = ids
                continue
            rebound = _rebound_names(stmt)
            for name in rebound:
                live_functions.pop(name, None)
                live_classes.pop(name, None)
            disabled = _disabled_test_targets(stmt, env)
            if disabled.module:
                module_enabled = disabled.module_enabled
            for func_name in disabled.functions:
                live_functions.pop(func_name, None)
            for class_name in disabled.classes:
                live_classes.pop(class_name, None)
            for class_name, method_name in disabled.methods:
                _drop_class_method(live_classes, self.relative, class_name, method_name)
            attr_target = _attribute_target(stmt)
            if attr_target is not None and attr_target[1] != "__test__":
                _drop_class_method(live_classes, self.relative, attr_target[0], attr_target[1])
        if not module_enabled:
            return frozenset(), None
        node_ids: set[str] = set()
        for ids in live_functions.values():
            node_ids.update(ids)
        for ids in live_classes.values():
            node_ids.update(ids)
        return frozenset(node_ids), None

    def _collect_class(
        self,
        node: ast.ClassDef,
        qualname: str,
        module_env: _StaticEvalEnv,
    ) -> tuple[set[str], str | None]:
        if not _class_is_collectable(
            node, self.config, self.aliases, self.unittest_modules, self.testcase_classes
        ):
            nested_ids: set[str] = set()
            for child in node.body:
                if isinstance(child, ast.ClassDef):
                    child_ids, error = self._collect_class(
                        child, f"{qualname}::{child.name}", module_env
                    )
                    if error is not None:
                        return set(), error
                    nested_ids.update(child_ids)
            return nested_ids, None
        if _class_defines_constructor(node) and node.name not in self.testcase_classes:
            return set(), None
        env = module_env.child()
        live_methods: dict[str, set[str]] = {}
        nested: dict[str, set[str]] = {}
        class_enabled = True
        for stmt in node.body:
            bind_error = self._bind_statement(stmt, env)
            if bind_error is not None:
                return set(), bind_error
            if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
                nested.pop(stmt.name, None)
                if _matches_any_pattern(stmt.name, self.config.python_functions):
                    ids, error = self._node_ids_for_function(stmt, f"{qualname}::{stmt.name}", env)
                    if error is not None:
                        return set(), error
                    live_methods[stmt.name] = ids
                else:
                    live_methods.pop(stmt.name, None)
                continue
            if isinstance(stmt, ast.ClassDef):
                live_methods.pop(stmt.name, None)
                ids, error = self._collect_class(stmt, f"{qualname}::{stmt.name}", env)
                if error is not None:
                    return set(), error
                nested[stmt.name] = ids
                continue
            rebound = _rebound_names(stmt)
            for name in rebound:
                live_methods.pop(name, None)
                nested.pop(name, None)
            disabled = _disabled_test_targets(stmt, env)
            if disabled.class_flag:
                class_enabled = disabled.class_enabled
            for method_name in disabled.functions:
                live_methods.pop(method_name, None)
        if not class_enabled:
            return set(), None
        found: set[str] = set()
        for ids in live_methods.values():
            found.update(ids)
        for ids in nested.values():
            found.update(ids)
        return found, None

    def _node_ids_for_function(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef,
        qualname: str,
        env: _StaticEvalEnv,
    ) -> tuple[set[str], str | None]:
        if not _dunder_test_enabled(node.name, env, default=True):
            return set(), None
        if _is_fixture_function(node):
            return set(), None
        expansions, error = _parametrize_expansions(node, env)
        if error is not None:
            return set(), f"{self.relative}::{qualname} {error}"
        base = f"{self.relative}::{qualname}"
        if expansions is None:
            return {base}, None
        if not expansions:
            return set(), None
        return {f"{base}[{item}]" for item in expansions}, None

    def _bind_statement(self, stmt: ast.stmt, env: _StaticEvalEnv) -> str | None:
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                env.bindings[alias.asname or alias.name.split(".")[0]] = _UNRESOLVED
            return None
        if isinstance(stmt, ast.ImportFrom):
            loaded = self._load_imported_bindings(stmt, env)
            for alias in stmt.names:
                if alias.name == "*":
                    env.bindings.update(loaded)
                    continue
                env.bindings[alias.asname or alias.name] = loaded.get(alias.name, _UNRESOLVED)
            return None
        if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
            env.functions[stmt.name] = stmt
            env.bindings[stmt.name] = _UNRESOLVED
            return None
        if isinstance(stmt, ast.ClassDef):
            env.bindings[stmt.name] = _UNRESOLVED
            return None
        if isinstance(stmt, ast.Assign):
            value = env.eval(stmt.value)
            for target in stmt.targets:
                _store_binding(target, value, env)
            return None
        if isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
            _store_binding(stmt.target, env.eval(stmt.value), env)
            return None
        if isinstance(stmt, ast.AugAssign):
            _store_binding(stmt.target, _UNRESOLVED, env)
            return None
        if isinstance(stmt, ast.Delete):
            for target in stmt.targets:
                _store_binding(target, _UNRESOLVED, env)
            return None
        return None

    def _load_imported_bindings(
        self, stmt: ast.ImportFrom, env: _StaticEvalEnv
    ) -> dict[str, object]:
        module_file = _resolve_imported_module(self.repo_root, self.file_path, stmt)
        if module_file is None:
            return {}
        cached = self.import_cache.get(module_file)
        if cached is not None:
            return cached
        relative = module_file.relative_to(self.repo_root).as_posix()
        tree, error = _parse_python_file(module_file, relative)
        if error is not None or tree is None:
            self.import_cache[module_file] = {}
            return {}
        nested = _StaticTestCollector(self.repo_root, module_file, relative, self.config)
        nested.import_cache = self.import_cache
        imported_env = _StaticEvalEnv(
            repo_root=self.repo_root,
            file_path=module_file,
            bindings={"__file__": str(module_file)},
            functions={},
            collector=nested,
        )
        self.import_cache[module_file] = imported_env.bindings
        for child in tree.body:
            nested._bind_statement(child, imported_env)
        self.import_cache[module_file] = dict(imported_env.bindings)
        return self.import_cache[module_file]


@dataclass
class _StaticEvalEnv:
    repo_root: Path
    file_path: Path
    bindings: dict[str, object]
    functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef]
    collector: _StaticTestCollector

    def child(self) -> _StaticEvalEnv:
        return _StaticEvalEnv(
            repo_root=self.repo_root,
            file_path=self.file_path,
            bindings=dict(self.bindings),
            functions=dict(self.functions),
            collector=self.collector,
        )

    def eval(self, node: ast.AST) -> object:
        return _eval_static(node, self)


@dataclass(frozen=True)
class _DisabledTests:
    module: bool = False
    module_enabled: bool = True
    class_flag: bool = False
    class_enabled: bool = True
    functions: tuple[str, ...] = ()
    classes: tuple[str, ...] = ()
    methods: tuple[tuple[str, str], ...] = ()


def _dunder_test_enabled(name: str, env: _StaticEvalEnv, default: bool) -> bool:
    key = f"{name}.__test__"
    if key not in env.bindings:
        return default
    return env.bindings[key] is True


def _literal_true(value: object) -> bool:
    return value is True


def _rebound_names(stmt: ast.stmt) -> tuple[str, ...]:
    names: list[str] = []
    if isinstance(stmt, ast.Assign):
        for target in stmt.targets:
            names.extend(_target_names(target))
    elif isinstance(stmt, ast.AnnAssign | ast.AugAssign):
        names.extend(_target_names(stmt.target))
    elif isinstance(stmt, ast.Delete):
        for target in stmt.targets:
            names.extend(_target_names(target))
    return tuple(names)


def _target_names(target: ast.AST) -> list[str]:
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, ast.Tuple | ast.List):
        names: list[str] = []
        for elt in target.elts:
            names.extend(_target_names(elt))
        return names
    return []


def _store_binding(target: ast.AST, value: object, env: _StaticEvalEnv) -> None:
    if isinstance(target, ast.Name):
        env.bindings[target.id] = value
        return
    if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
        env.bindings[f"{target.value.id}.{target.attr}"] = value
        return
    if isinstance(target, ast.Tuple | ast.List) and isinstance(value, tuple | list):
        sequence = list(cast(Sequence[object], value))
        if len(sequence) == len(target.elts):
            for elt, item in zip(target.elts, sequence, strict=True):
                _store_binding(elt, item, env)


def _disabled_test_targets(stmt: ast.stmt, env: _StaticEvalEnv) -> _DisabledTests:
    functions: list[str] = []
    classes: list[str] = []
    methods: list[tuple[str, str]] = []
    module = False
    module_enabled = True
    class_flag = False
    class_enabled = True

    def disable_name(name: str) -> None:
        functions.append(name)

    if isinstance(stmt, ast.Assign):
        value = env.eval(stmt.value)
        for target in stmt.targets:
            if isinstance(target, ast.Name) and target.id == "__test__":
                module = True
                module_enabled = _literal_true(value)
                class_flag = True
                class_enabled = _literal_true(value)
            elif (
                isinstance(target, ast.Attribute)
                and target.attr == "__test__"
                and isinstance(target.value, ast.Name)
                and not _literal_true(value)
            ):
                disable_name(target.value.id)
                classes.append(target.value.id)
    elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
        value = env.eval(stmt.value)
        target = stmt.target
        if isinstance(target, ast.Name) and target.id == "__test__":
            module = True
            module_enabled = _literal_true(value)
            class_flag = True
            class_enabled = _literal_true(value)
        elif (
            isinstance(target, ast.Attribute)
            and target.attr == "__test__"
            and isinstance(target.value, ast.Name)
            and not _literal_true(value)
        ):
            disable_name(target.value.id)
            classes.append(target.value.id)
    elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
        call = stmt.value
        if isinstance(call.func, ast.Name) and call.func.id == "setattr" and len(call.args) >= 3:
            owner = call.args[0]
            attr = env.eval(call.args[1])
            value = env.eval(call.args[2])
            if attr == "__test__" and isinstance(owner, ast.Name) and not _literal_true(value):
                disable_name(owner.id)
                classes.append(owner.id)
    return _DisabledTests(
        module=module,
        module_enabled=module_enabled,
        class_flag=class_flag,
        class_enabled=class_enabled,
        functions=tuple(functions),
        classes=tuple(classes),
        methods=tuple(methods),
    )


def _parametrize_expansions(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    env: _StaticEvalEnv,
) -> tuple[tuple[str, ...] | None, str | None]:
    layers: list[tuple[tuple[str, ...], tuple[object, ...], tuple[str, ...] | None]] = []
    for decorator in reversed(node.decorator_list):
        parsed, error = _parse_parametrize_decorator(decorator, env)
        if error is not None:
            return None, error
        if parsed is not None:
            layers.append(parsed)
    if not layers:
        return None, None
    combinations: list[tuple[str, ...]] = [()]
    for _argnames, values, ids in layers:
        if not values:
            return (), None
        next_combos: list[tuple[str, ...]] = []
        rendered_ids = (
            ids if ids is not None else tuple(_parametrize_value_id(value) for value in values)
        )
        if len(rendered_ids) != len(values):
            return None, "parametrize ids 与 argvalues 数量不一致"
        for prefix in combinations:
            for item_id in rendered_ids:
                next_combos.append((*prefix, item_id))
        combinations = next_combos
    return tuple("-".join(parts) for parts in combinations), None


def _parse_parametrize_decorator(
    decorator: ast.expr,
    env: _StaticEvalEnv,
) -> tuple[tuple[tuple[str, ...], tuple[object, ...], tuple[str, ...] | None] | None, str | None]:
    if not isinstance(decorator, ast.Call) or not _is_parametrize_func(decorator.func):
        return None, None
    if len(decorator.args) < 2:
        return None, "parametrize 缺少 argvalues"
    argnames = _parse_argnames(decorator.args[0], env)
    if argnames is None:
        return None, "parametrize argnames 无法静态解析"
    values = env.eval(decorator.args[1])
    sequence = _as_param_sequence(values)
    if sequence is None:
        return None, "parametrize argvalues 无法静态解析"
    ids: tuple[str, ...] | None = None
    for keyword in decorator.keywords:
        if keyword.arg == "ids":
            raw_ids = env.eval(keyword.value)
            parsed_ids = _as_id_sequence(raw_ids)
            if parsed_ids is None:
                return None, "parametrize ids 无法静态解析"
            ids = parsed_ids
    entries: list[object] = []
    explicit_ids: list[str] = []
    for item in sequence:
        if isinstance(item, _ParamEntry):
            entries.append(item.value)
            if item.ident is not None:
                explicit_ids.append(item.ident)
        else:
            entries.append(item)
    if explicit_ids:
        if len(explicit_ids) != len(entries):
            return None, "parametrize ids 无法静态解析"
        ids = tuple(explicit_ids)
    return (argnames, tuple(entries), ids), None


@dataclass(frozen=True)
class _ParamEntry:
    value: object
    ident: str | None


def _is_parametrize_func(node: ast.expr) -> bool:
    parts = _attribute_parts(node)
    return bool(parts) and parts[-1] == "parametrize"


def _is_fixture_function(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if isinstance(target, ast.Name) and target.id == "fixture":
            return True
        parts = _attribute_parts(target)
        if parts and parts[-1] == "fixture":
            return True
    return False


def _parse_argnames(node: ast.expr, env: _StaticEvalEnv) -> tuple[str, ...] | None:
    value = env.eval(node)
    if isinstance(value, str):
        names = tuple(part.strip() for part in value.split(",") if part.strip())
        return names or None
    if isinstance(value, tuple | list):
        parsed: list[str] = []
        for item in cast(Sequence[object], value):
            if not isinstance(item, str):
                return None
            parsed.append(item)
        return tuple(parsed) or None
    return None


def _as_param_sequence(value: object) -> tuple[object, ...] | None:
    if value is _UNRESOLVED or value is None:
        return None
    if isinstance(value, tuple | list):
        return tuple(cast(Sequence[object], value))
    if isinstance(value, set | frozenset):
        items = list(cast(set[object], value))
        items.sort(key=repr)
        return tuple(items)
    return None


def _as_id_sequence(value: object) -> tuple[str, ...] | None:
    sequence = _as_param_sequence(value)
    if sequence is None:
        return None
    ids: list[str] = []
    for item in sequence:
        if not isinstance(item, str):
            return None
        ids.append(item)
    return tuple(ids)


def _parametrize_value_id(value: object) -> str:
    if isinstance(value, _ParamEntry):
        if value.ident is not None:
            return value.ident
        return _parametrize_value_id(value.value)
    if isinstance(value, tuple | list):
        return "-".join(_parametrize_value_id(item) for item in cast(Sequence[object], value))
    if isinstance(value, Path):
        return value.name
    if isinstance(value, bool):
        return str(value)
    if value is None:
        return "None"
    return str(value)


def _resolve_imported_module(
    repo_root: Path, current_file: Path, stmt: ast.ImportFrom
) -> Path | None:
    if stmt.level:
        base = current_file.parent
        for _ in range(stmt.level - 1):
            base = base.parent
        candidate = base.joinpath(*stmt.module.split(".")) if stmt.module else base
    elif stmt.module:
        candidate = repo_root.joinpath(*stmt.module.split("."))
    else:
        return None
    for path in (candidate.with_suffix(".py"), candidate / "__init__.py"):
        try:
            resolved = path.resolve()
            resolved.relative_to(repo_root)
        except (OSError, ValueError):
            continue
        if resolved.is_file():
            return resolved
    return None


def _eval_static(node: ast.AST, env: _StaticEvalEnv) -> object:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id == "__file__":
            return str(env.file_path)
        return env.bindings.get(node.id, _UNRESOLVED)
    if isinstance(node, ast.Tuple):
        return tuple(env.eval(elt) for elt in node.elts)
    if isinstance(node, ast.List):
        return [env.eval(elt) for elt in node.elts]
    if isinstance(node, ast.Set):
        values = [env.eval(elt) for elt in node.elts]
        if any(item is _UNRESOLVED for item in values):
            return _UNRESOLVED
        try:
            return set(values)
        except TypeError:
            return _UNRESOLVED
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        value = env.eval(node.operand)
        if isinstance(value, int | float):
            return -value
        return _UNRESOLVED
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = env.eval(node.left)
        right = env.eval(node.right)
        if isinstance(left, str) and isinstance(right, str):
            return left + right
        if isinstance(left, Path) and isinstance(right, str):
            return left / right
        return _UNRESOLVED
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        left = env.eval(node.left)
        right = env.eval(node.right)
        if isinstance(left, Path) and isinstance(right, str):
            return left / right
        return _UNRESOLVED
    if isinstance(node, ast.Attribute):
        return _eval_attribute(node, env)
    if isinstance(node, ast.Subscript):
        return _eval_subscript(node, env)
    if isinstance(node, ast.Call):
        return _eval_call(node, env)
    if isinstance(node, ast.ListComp | ast.GeneratorExp | ast.SetComp):
        return _eval_comprehension(node, env)
    if isinstance(node, ast.Compare):
        return _eval_compare(node, env)
    if isinstance(node, ast.BoolOp):
        return _eval_bool(node, env)
    if isinstance(node, ast.IfExp):
        test = env.eval(node.test)
        if test is _UNRESOLVED:
            return _UNRESOLVED
        return env.eval(node.body if test else node.orelse)
    return _UNRESOLVED


def _eval_attribute(node: ast.Attribute, env: _StaticEvalEnv) -> object:
    value = env.eval(node.value)
    if value is _UNRESOLVED:
        return _UNRESOLVED
    if isinstance(value, Path):
        if node.attr == "name":
            return value.name
        if node.attr == "parents":
            return value.parents
        if node.attr == "parent":
            return value.parent
        return _UNRESOLVED
    if node.attr == "__test__":
        key = f"{node.value.id}.__test__" if isinstance(node.value, ast.Name) else ""
        return env.bindings.get(key, _UNRESOLVED)
    return _UNRESOLVED


def _eval_subscript(node: ast.Subscript, env: _StaticEvalEnv) -> object:
    value = env.eval(node.value)
    index = env.eval(node.slice)
    if value is _UNRESOLVED or not isinstance(index, int):
        return _UNRESOLVED
    getter = getattr(value, "__getitem__", None)
    if getter is None:
        return _UNRESOLVED
    try:
        return getter(index)
    except (IndexError, KeyError, TypeError):
        return _UNRESOLVED


def _eval_call(node: ast.Call, env: _StaticEvalEnv) -> object:
    if isinstance(node.func, ast.Name) and node.func.id in {"tuple", "list", "set", "sorted"}:
        if len(node.args) != 1:
            return _UNRESOLVED
        value = env.eval(node.args[0])
        sequence = _as_param_sequence(value)
        if sequence is None and not isinstance(value, list | tuple | set | frozenset):
            if isinstance(value, Path):
                return _UNRESOLVED
            try:
                sequence = tuple(cast(Iterable[object], value))
            except TypeError:
                return _UNRESOLVED
        if sequence is None:
            return _UNRESOLVED
        if node.func.id == "tuple":
            return tuple(sequence)
        if node.func.id == "list":
            return list(sequence)
        if node.func.id == "set":
            try:
                return set(sequence)
            except TypeError:
                return _UNRESOLVED
        reverse = False
        for keyword in node.keywords:
            if keyword.arg == "reverse":
                flag = env.eval(keyword.value)
                reverse = bool(flag)
        try:
            ordered = sorted(sequence, key=repr, reverse=reverse)
            return ordered
        except TypeError:
            return _UNRESOLVED
    if isinstance(node.func, ast.Name) and node.func.id == "Path":
        if len(node.args) != 1:
            return _UNRESOLVED
        value = env.eval(node.args[0])
        if isinstance(value, str | Path):
            return Path(value)
        return _UNRESOLVED
    if isinstance(node.func, ast.Attribute):
        owner = env.eval(node.func.value)
        if isinstance(owner, Path):
            return _eval_path_call(owner, node, env)
        if node.func.attr == "startswith" and isinstance(owner, str) and node.args:
            prefix = env.eval(node.args[0])
            if isinstance(prefix, str):
                return owner.startswith(prefix)
        if isinstance(owner, str) and node.func.attr in {"lstrip", "rstrip", "strip"}:
            if not node.args:
                method = getattr(owner, node.func.attr)
                return method()
            chars = env.eval(node.args[0])
            if isinstance(chars, str):
                method = getattr(owner, node.func.attr)
                return method(chars)
        if node.func.attr == "param" or (
            isinstance(node.func.value, ast.Attribute) and node.func.attr == "param"
        ):
            return _eval_pytest_param(node, env)
    if _is_pytest_param_func(node.func):
        return _eval_pytest_param(node, env)
    if isinstance(node.func, ast.Name) and node.func.id in env.functions:
        return _eval_helper_call(env.functions[node.func.id], node, env)
    return _UNRESOLVED


def _is_pytest_param_func(node: ast.expr) -> bool:
    parts = _attribute_parts(node)
    return bool(parts) and parts[-1] == "param"


def _eval_pytest_param(node: ast.Call, env: _StaticEvalEnv) -> object:
    values = tuple(env.eval(arg) for arg in node.args)
    if any(item is _UNRESOLVED for item in values):
        return _UNRESOLVED
    ident: str | None = None
    for keyword in node.keywords:
        if keyword.arg == "id":
            raw = env.eval(keyword.value)
            if not isinstance(raw, str):
                return _UNRESOLVED
            ident = raw
    value: object = values[0] if len(values) == 1 else values
    return _ParamEntry(value=value, ident=ident)


def _eval_path_call(owner: Path, node: ast.Call, env: _StaticEvalEnv) -> object:
    attr = node.func.attr if isinstance(node.func, ast.Attribute) else ""
    try:
        resolved = owner if owner.is_absolute() else (env.file_path.parent / owner)
        resolved = resolved.resolve()
        resolved.relative_to(env.repo_root)
    except (OSError, ValueError):
        return _UNRESOLVED
    if attr == "resolve" and not node.args:
        return resolved
    if attr == "iterdir" and not node.args:
        try:
            return tuple(sorted(resolved.iterdir(), key=lambda item: item.name))
        except OSError:
            return _UNRESOLVED
    if attr in {"glob", "rglob"} and node.args:
        pattern = env.eval(node.args[0])
        if not isinstance(pattern, str):
            return _UNRESOLVED
        iterator = resolved.glob(pattern) if attr == "glob" else resolved.rglob(pattern)
        found: list[Path] = []
        for item in iterator:
            try:
                item.resolve().relative_to(env.repo_root)
            except (OSError, ValueError):
                return _UNRESOLVED
            found.append(item)
        found.sort(key=lambda item: item.as_posix())
        return tuple(found)
    if attr == "is_dir" and not node.args:
        return resolved.is_dir()
    if attr == "is_file" and not node.args:
        return resolved.is_file()
    return _UNRESOLVED


def _eval_helper_call(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    call: ast.Call,
    env: _StaticEvalEnv,
) -> object:
    if call.keywords or len(call.args) != len(func.args.args):
        return _UNRESOLVED
    local = env.child()
    for arg, raw in zip(func.args.args, call.args, strict=True):
        local.bindings[arg.arg] = env.eval(raw)
    if (
        len(func.body) != 1
        or not isinstance(func.body[0], ast.Return)
        or func.body[0].value is None
    ):
        return _UNRESOLVED
    return local.eval(func.body[0].value)


def _eval_comprehension(
    node: ast.ListComp | ast.GeneratorExp | ast.SetComp,
    env: _StaticEvalEnv,
) -> object:
    if len(node.generators) != 1:
        return _UNRESOLVED
    generator = node.generators[0]
    if generator.is_async:
        return _UNRESOLVED
    iterable = env.eval(generator.iter)
    sequence = _as_param_sequence(iterable)
    if sequence is None:
        return _UNRESOLVED
    found: list[object] = []
    for item in sequence:
        local = env.child()
        _store_binding(generator.target, item, local)
        matched = True
        for condition in generator.ifs:
            flag = local.eval(condition)
            if flag is _UNRESOLVED:
                return _UNRESOLVED
            if not flag:
                matched = False
                break
        if matched:
            found.append(local.eval(node.elt))
    if any(item is _UNRESOLVED for item in found):
        return _UNRESOLVED
    if isinstance(node, ast.SetComp):
        try:
            return set(found)
        except TypeError:
            return _UNRESOLVED
    return found


def _eval_compare(node: ast.Compare, env: _StaticEvalEnv) -> object:
    left = env.eval(node.left)
    if left is _UNRESOLVED or len(node.ops) != 1 or len(node.comparators) != 1:
        return _UNRESOLVED
    right = env.eval(node.comparators[0])
    if right is _UNRESOLVED:
        return _UNRESOLVED
    op = node.ops[0]
    try:
        if isinstance(op, ast.Eq):
            return left == right
        if isinstance(op, ast.NotEq):
            return left != right
        if isinstance(op, ast.In):
            contained = _static_contains(right, left)
            return contained
        if isinstance(op, ast.NotIn):
            contained = _static_contains(right, left)
            if contained is _UNRESOLVED:
                return _UNRESOLVED
            return not contained
    except TypeError:
        return _UNRESOLVED
    return _UNRESOLVED


def _static_contains(container: object, item: object) -> object:
    if isinstance(container, str):
        return isinstance(item, str) and item in container
    if isinstance(container, tuple | list | set | frozenset | dict):
        try:
            return item in container
        except TypeError:
            return _UNRESOLVED
    return _UNRESOLVED


def _eval_bool(node: ast.BoolOp, env: _StaticEvalEnv) -> object:
    if isinstance(node.op, ast.And):
        result: object = True
        for value in node.values:
            result = env.eval(value)
            if result is _UNRESOLVED:
                return _UNRESOLVED
            if not result:
                return result
        return result
    result = False
    for value in node.values:
        result = env.eval(value)
        if result is _UNRESOLVED:
            return _UNRESOLVED
        if result:
            return result
    return result


def _attribute_target(stmt: ast.stmt) -> tuple[str, str] | None:
    target: ast.AST | None = None
    if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
        target = stmt.targets[0]
    elif isinstance(stmt, ast.AnnAssign | ast.AugAssign):
        target = stmt.target
    elif isinstance(stmt, ast.Delete) and len(stmt.targets) == 1:
        target = stmt.targets[0]
    if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
        return target.value.id, target.attr
    return None


def _drop_class_method(
    live_classes: dict[str, set[str]],
    relative: str,
    class_name: str,
    method_name: str,
) -> None:
    class_ids = live_classes.get(class_name)
    if class_ids is None:
        return
    prefix = f"{relative}::{class_name}::{method_name}"
    live_classes[class_name] = {
        node_id
        for node_id in class_ids
        if node_id != prefix and not node_id.startswith(prefix + "[")
    }


def _class_is_collectable(
    node: ast.ClassDef,
    config: _StaticPytestCollectConfig,
    aliases: frozenset[str],
    unittest_modules: frozenset[str],
    testcase_classes: frozenset[str],
) -> bool:
    if node.name in testcase_classes:
        return True
    if _matches_any_pattern(node.name, config.python_classes):
        return True
    return any(_is_unittest_testcase_base(base, aliases, unittest_modules) for base in node.bases)


def _unittest_subclass_names(
    tree: ast.Module,
    aliases: frozenset[str],
    unittest_modules: frozenset[str],
) -> frozenset[str]:
    classes: dict[str, tuple[str, ...]] = {}

    def walk(body: Sequence[ast.stmt]) -> None:
        for node in body:
            if not isinstance(node, ast.ClassDef):
                continue
            bases: list[str] = []
            for base in node.bases:
                if _is_unittest_testcase_base(base, aliases, unittest_modules):
                    bases.append("<testcase>")
                elif isinstance(base, ast.Name):
                    bases.append(base.id)
            classes[node.name] = tuple(bases)
            walk(node.body)

    walk(tree.body)
    found: set[str] = set()
    changed = True
    while changed:
        changed = False
        for name, bases in classes.items():
            if name in found:
                continue
            if any(base == "<testcase>" or base in found for base in bases):
                found.add(name)
                changed = True
    return frozenset(found)


def _class_defines_constructor(node: ast.ClassDef) -> bool:
    for child in node.body:
        if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) and child.name in {
            "__init__",
            "__new__",
        }:
            return True
    return False


def _is_unittest_testcase_base(
    base: ast.expr, aliases: frozenset[str], unittest_modules: frozenset[str]
) -> bool:
    if isinstance(base, ast.Name):
        return base.id in aliases
    parts = _attribute_parts(base)
    if not parts:
        return False
    if parts[-1] not in _UNITTEST_TESTCASE_NAMES:
        return False
    if len(parts) == 1:
        return True
    return parts[0] in unittest_modules or parts[0] == "unittest"


def _unittest_bindings(tree: ast.Module) -> tuple[frozenset[str], frozenset[str]]:
    aliases = set(_UNITTEST_TESTCASE_NAMES)
    modules = {"unittest"}
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "unittest" or alias.name.startswith("unittest."):
                    modules.add(alias.asname or "unittest")
        elif isinstance(node, ast.ImportFrom) and node.module in {"unittest", "unittest.case"}:
            for alias in node.names:
                if alias.name == "*":
                    aliases.update(_UNITTEST_TESTCASE_NAMES)
                elif alias.name in _UNITTEST_TESTCASE_NAMES:
                    aliases.add(alias.asname or alias.name)
    return frozenset(aliases), frozenset(modules)


def collect_skip_markers(repo_root: Path) -> Counter[tuple[str, str]]:
    counts: Counter[tuple[str, str]] = Counter()
    for path in _iter_python_files(repo_root):
        relative = path.relative_to(repo_root).as_posix()
        if not _is_test_or_conftest(relative):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
        except (OSError, SyntaxError, UnicodeDecodeError):
            counts[(relative, "unreadable")] += 1
            continue
        for marker in _markers_in_tree(tree):
            counts[(relative, marker)] += 1
    return counts


def workflow_jobs(repo_root: Path) -> dict[str, WorkflowJob]:
    jobs: dict[str, WorkflowJob] = {}
    for path in _workflow_files(repo_root):
        relative = path.relative_to(repo_root).as_posix()
        text, error = _try_read_text(path)
        if error is not None or text is None:
            continue
        try:
            parsed = _parse_workflow_jobs(relative, text)
        except yaml.YAMLError:
            continue
        jobs.update(parsed)
    return jobs


def workflow_job_display_names(repo_root: Path) -> dict[str, str]:
    return {key: job.display_name for key, job in workflow_jobs(repo_root).items()}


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
    if base_ids and not head_ids:
        findings.append(
            Finding(
                "collected-tests",
                "main 有测试，但 PR 收集到的 node id 为空",
            )
        )
        return findings
    allowed = _removed_test_ids(head)
    missing = sorted(node_id for node_id in base_ids if node_id not in head_ids)
    unlisted = [node_id for node_id in missing if node_id not in allowed]
    if unlisted:
        findings.append(
            Finding(
                "collected-tests",
                "main 的测试 node id 在 PR 中缺失：" + ", ".join(unlisted),
            )
        )
    return findings


def _check_removed_tests_list(base: Path, head: Path) -> list[Finding]:
    base_path = base / REMOVED_TESTS_FILE
    head_path = head / REMOVED_TESTS_FILE
    if head_path.is_file() and (
        not base_path.is_file() or base_path.read_bytes() != head_path.read_bytes()
    ):
        return [
            Finding(
                "removed-tests-list",
                f"{REMOVED_TESTS_FILE} 被新增或修改，视为削弱，交所有者处理",
            )
        ]
    if base_path.is_file() and not head_path.is_file():
        return [
            Finding(
                "removed-tests-list",
                f"{REMOVED_TESTS_FILE} 被删除，视为削弱，交所有者处理",
            )
        ]
    return []


def _check_pytest_ini_options_removed(base: Path, head: Path) -> list[Finding]:
    if not _pyproject_has_pytest_ini_options(base):
        return []
    if not _pyproject_has_pytest_ini_options(head):
        source = _pytest_config_source_name(head) or "默认发现"
        return [
            Finding(
                "pytest-config",
                f"根 pyproject.toml 删除了 [tool.pytest.ini_options]，pytest 将改用 {source}",
            )
        ]
    if _pyproject_pytest_ini_options(base) and not _pyproject_pytest_ini_options(head):
        source = _pytest_config_source_name(head) or "pyproject.toml"
        return [
            Finding(
                "pytest-config",
                "根 pyproject.toml 清空了 [tool.pytest.ini_options]，"
                f"pytest 当前配置文件为 {source}",
            )
        ]
    return []


def _check_pytest_filter_args(base: Path, head: Path) -> list[Finding]:
    added = _added_disallowed_addopts_units(base, head)
    if added:
        source = _pytest_config_source_name(head) or "pytest 配置"
        return [
            Finding(
                "pytest-filter-args",
                f"pytest addopts 新增未允许参数（{source}）：" + ", ".join(added),
            )
        ]
    return []


def _check_conftest_hooks(base: Path, head: Path) -> list[Finding]:
    base_hooks = _conftest_hooks(base)
    head_hooks = _conftest_hooks(head)
    findings: list[Finding] = []
    for key, head_count in sorted(head_hooks.items()):
        if head_count > base_hooks.get(key, 0):
            relative, hook = key
            findings.append(
                Finding(
                    "conftest-hooks",
                    f"conftest 新增收集削弱钩子 {hook}：{relative}",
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
    for job in workflow_jobs(head).values():
        location = f"{job.workflow}:{job.job_id}"
        if job.continue_on_error:
            findings.append(
                Finding(
                    "workflow-soft-fail",
                    f"作业 continue-on-error：{location}",
                )
            )
        if job.if_value is not None and "always()" in job.if_value:
            findings.append(
                Finding(
                    "workflow-soft-fail",
                    f"作业 if 含 always()：{location}",
                )
            )
        for step in job.steps:
            step_loc = f"{location}/{step.key}"
            if step.continue_on_error:
                findings.append(
                    Finding(
                        "workflow-soft-fail",
                        f"步骤 continue-on-error：{step_loc}",
                    )
                )
            if step.if_value is not None and "always()" in step.if_value:
                findings.append(
                    Finding(
                        "workflow-soft-fail",
                        f"步骤 if 含 always()：{step_loc}",
                    )
                )
            if step.run is None:
                continue
            for label, pattern in SHELL_SOFT_FAIL_PATTERNS:
                if pattern.search(step.run):
                    findings.append(
                        Finding(
                            "workflow-soft-fail",
                            f"工作流含软失败写法 `{label}`：{step_loc}",
                        )
                    )
    return findings


WORKFLOW_EQUAL_KEYS: tuple[str, ...] = (
    "on",
    "env",
    "defaults",
    "permissions",
    "concurrency",
)
TRUSTED_CHECKOUT_REFS: frozenset[str] = frozenset(
    {
        "main",
        "${{ github.event.pull_request.base.ref }}",
    }
)
FORK_FAIL_CLOSED_IF = (
    "github.event.pull_request.head.repo == null || "
    "github.event.pull_request.head.repo.full_name != github.repository"
)
SECRETS_IDENTIFIER = re.compile(r"\bsecrets\b")


def _check_required_job_integrity(base: Path, head: Path) -> list[Finding]:
    base_docs = _workflow_documents(base)
    head_docs = _workflow_documents(head)
    findings: list[Finding] = []
    for workflow, base_doc in sorted(base_docs.items()):
        base_jobs = _document_jobs(base_doc)
        if not base_jobs:
            continue
        head_doc = _find_workflow_document(head_docs, workflow, base_jobs)
        if head_doc is None:
            findings.append(
                Finding(
                    "required-jobs",
                    f"含必过作业的工作流在 PR 中缺失：{workflow}",
                )
            )
            continue
        for key in WORKFLOW_EQUAL_KEYS:
            if _canon(base_doc.get(key)) != _canon(head_doc.get(key)):
                findings.append(
                    Finding(
                        "required-job-workflow",
                        f"工作流级 {key} 与 main 不一致：{workflow}",
                    )
                )
        head_jobs = _document_jobs(head_doc)
        for display_name, base_job in base_jobs:
            location = f"{workflow}:{display_name}"
            matches = _jobs_with_display_name(head_jobs, display_name)
            if len(matches) > 1:
                findings.append(
                    Finding(
                        "shadow-check",
                        f"同一工作流中必过检查名重复：{location}",
                    )
                )
                continue
            head_job = matches[0] if matches else None
            if head_job is None:
                findings.append(
                    Finding(
                        "required-jobs",
                        f"必过作业在 PR 中缺失：{display_name}（来自 {location}）",
                    )
                )
                continue
            if _canon(_job_without_steps(base_job)) != _canon(_job_without_steps(head_job)):
                findings.append(
                    Finding(
                        "required-job-keys",
                        f"必过作业除追加步骤外必须与 main 深相等：{location}",
                    )
                )
            base_steps = as_list(base_job.get("steps"))
            head_steps = as_list(head_job.get("steps"))
            if len(head_steps) < len(base_steps):
                findings.append(
                    Finding(
                        "required-job-steps",
                        f"必过作业步骤被删除：{location}",
                    )
                )
                continue
            for index, base_step in enumerate(base_steps):
                if _canon(base_step) != _canon(head_steps[index]):
                    findings.append(
                        Finding(
                            "required-job-steps",
                            f"必过作业已有步骤必须与 main 深相等：{location}#{index}",
                        )
                    )
    return findings


def _workflow_documents(repo_root: Path) -> dict[str, dict[str, object]]:
    documents: dict[str, dict[str, object]] = {}
    for path in _workflow_files(repo_root):
        relative = path.relative_to(repo_root).as_posix()
        text, error = _try_read_text(path)
        if error is not None or text is None:
            documents[relative] = {}
            continue
        try:
            documents[relative] = load_yaml_mapping(text)
        except yaml.YAMLError:
            documents[relative] = {}
    return documents


def _document_jobs(document: dict[str, object]) -> list[tuple[str, dict[str, object]]]:
    jobs: list[tuple[str, dict[str, object]]] = []
    for job_id, raw_job in as_mapping(document.get("jobs")).items():
        job = as_mapping(raw_job)
        display = _job_display_name(job, job_id)
        jobs.append((display, job))
    return jobs


def _find_workflow_document(
    documents: dict[str, dict[str, object]],
    workflow: str,
    base_jobs: list[tuple[str, dict[str, object]]],
) -> dict[str, object] | None:
    if workflow in documents:
        return documents[workflow]
    wanted = {name for name, _job in base_jobs}
    for document in documents.values():
        names = {name for name, _job in _document_jobs(document)}
        if wanted <= names:
            return document
    return None


def _jobs_with_display_name(
    jobs: list[tuple[str, dict[str, object]]], display_name: str
) -> list[dict[str, object]]:
    return [job for name, job in jobs if name == display_name]


def _job_without_steps(job: dict[str, object]) -> dict[str, object]:
    return {key: value for key, value in job.items() if key != "steps"}


def _canon(value: object) -> object:
    if isinstance(value, dict):
        mapping = as_mapping(cast(dict[object, object], value))
        return {key: _canon(mapping[key]) for key in sorted(mapping)}
    if isinstance(value, list):
        return [_canon(item) for item in as_list(cast(list[object], value))]
    return value


def _check_repo_guard_equality(base: Path, head: Path) -> list[Finding]:
    base_path = base / ".github" / "workflows" / "repo-guard.yml"
    head_path = head / ".github" / "workflows" / "repo-guard.yml"
    if not head_path.is_file():
        return [
            Finding(
                "repo-guard-security",
                "缺少 .github/workflows/repo-guard.yml",
            )
        ]
    if not base_path.is_file():
        return [
            Finding(
                "repo-guard-equality",
                "main 尚无 repo-guard.yml，PR 中的该文件视为需所有者处理的变更",
            )
        ]
    base_text, base_error = _try_read_text(base_path)
    head_text, head_error = _try_read_text(head_path)
    if head_error is not None or head_text is None:
        return [
            Finding(
                "unparseable-config",
                f"repo-guard.yml 无法读取：{head_error}",
            )
        ]
    if base_error is not None or base_text is None:
        return [
            Finding(
                "repo-guard-equality",
                "main 的 repo-guard.yml 无法读取",
            )
        ]
    try:
        base_doc = load_yaml_mapping(base_text)
        head_doc = load_yaml_mapping(head_text)
    except yaml.YAMLError as exc:
        return [
            Finding(
                "unparseable-config",
                f"repo-guard.yml 无法解析：{exc}",
            )
        ]
    if _canon(base_doc) != _canon(head_doc):
        return [
            Finding(
                "repo-guard-equality",
                "repo-guard.yml 的解析结果与 main 不是深相等",
            )
        ]
    return []


def _check_repo_guard_security(head: Path) -> list[Finding]:
    path = head / ".github" / "workflows" / "repo-guard.yml"
    if not path.is_file():
        return [
            Finding(
                "repo-guard-security",
                "缺少 .github/workflows/repo-guard.yml",
            )
        ]
    text, error = _try_read_text(path)
    if error is not None or text is None:
        return [
            Finding(
                "unparseable-config",
                f"repo-guard.yml 无法读取：{error}",
            )
        ]
    try:
        document = load_yaml_mapping(text)
    except yaml.YAMLError as exc:
        return [
            Finding(
                "unparseable-config",
                f"repo-guard.yml 无法解析：{exc}",
            )
        ]
    findings: list[Finding] = []
    trigger = as_mapping(document.get("on"))
    target = as_mapping(trigger.get("pull_request_target"))
    if set(trigger) != {"pull_request_target"}:
        findings.append(
            Finding("repo-guard-security", "repo-guard 只允许 pull_request_target 触发器")
        )
    branches = _string_list(target.get("branches"))
    if "main" not in branches:
        findings.append(Finding("repo-guard-security", "repo-guard 不再针对 main 分支"))
    types = set(_string_list(target.get("types")))
    required_types = {"opened", "synchronize", "reopened", "ready_for_review"}
    if not required_types <= types:
        findings.append(Finding("repo-guard-security", "repo-guard 触发类型被收窄或更改"))
    if not _permissions_are_read_only(document.get("permissions")):
        findings.append(
            Finding("repo-guard-security", "repo-guard 权限被放宽或不再是 contents: read")
        )
    jobs = as_mapping(document.get("jobs"))
    for job_id, raw_job in jobs.items():
        job = as_mapping(raw_job)
        if "permissions" in job and not _permissions_are_read_only(job.get("permissions")):
            findings.append(
                Finding(
                    "repo-guard-security",
                    f"repo-guard 作业权限被放宽：{job_id}",
                )
            )
    for value in _iter_strings(document):
        if SECRETS_IDENTIFIER.search(value):
            findings.append(Finding("repo-guard-security", "repo-guard 引用了 secrets"))
            break
        if "actions/cache" in value:
            findings.append(Finding("repo-guard-security", "repo-guard 启用了 actions/cache"))
            break
    steps = _repo_guard_steps(document)
    if not _has_fork_fail_closed(steps):
        findings.append(Finding("repo-guard-security", "repo-guard 去掉了 fork 失败关闭"))
    if not _trusted_checkout_is_allowlisted(steps):
        findings.append(
            Finding(
                "repo-guard-security",
                "repo-guard trusted 检出的 ref/repository 不在允许列表中",
            )
        )
    for step in steps:
        uses = as_optional_str(step.get("uses")) or ""
        with_values = as_mapping(step.get("with"))
        if uses.startswith("actions/checkout") and not _is_false(
            with_values.get("persist-credentials")
        ):
            findings.append(
                Finding(
                    "repo-guard-security",
                    "repo-guard checkout 未设置 persist-credentials: false",
                )
            )
        if "enable-cache" in with_values and not _is_false(with_values.get("enable-cache")):
            findings.append(Finding("repo-guard-security", "repo-guard 启用了缓存"))
        working = as_optional_str(step.get("working-directory"))
        run = as_optional_str(step.get("run")) or ""
        if "tools.ci.repo_guard" in run or "tools/ci/repo_guard" in run:
            if working != "trusted":
                findings.append(
                    Finding(
                        "repo-guard-security",
                        "repo-guard 未从 trusted/ 运行闸门脚本",
                    )
                )
            if working == "pr" or "python ../pr" in run or "pr/tools/ci" in run:
                findings.append(
                    Finding(
                        "repo-guard-security",
                        "repo-guard 执行了 pr/ 中的闸门脚本",
                    )
                )
    return findings


def _check_pyright_strict(head: Path) -> list[Finding]:
    findings: list[Finding] = []
    configs = _iter_pyright_configs(head)
    root_mode = _pyright_mode(head)
    if root_mode != "strict":
        shown = root_mode if root_mode is not None else "未设置"
        findings.append(
            Finding(
                "pyright-strict",
                f"pyright 不再是 strict（当前：{shown}）",
            )
        )
    for relative, config in configs.items():
        if relative == "pyproject.toml":
            continue
        mode = config.get("typeCheckingMode")
        if relative.endswith("pyrightconfig.json") and "typeCheckingMode" not in config:
            mode = "standard"
        if mode != "strict":
            shown = mode if isinstance(mode, str) else "未设置"
            findings.append(
                Finding(
                    "pyright-strict",
                    f"pyright 不再是 strict：{relative}（当前：{shown}）",
                )
            )
    return findings


def _check_nested_tool_configs(base: Path, head: Path) -> list[Finding]:
    findings: list[Finding] = []
    base_files = _relative_files(base)
    head_files = _relative_files(head)
    for relative in sorted(set(base_files) | set(head_files)):
        if not _is_nested_tool_config(relative):
            continue
        if Path(relative).name == "conftest.py":
            continue
        base_path = base_files.get(relative)
        head_path = head_files.get(relative)
        if (
            base_path is None
            or head_path is None
            or (base_path.read_bytes() != head_path.read_bytes())
        ):
            findings.append(
                Finding(
                    "nested-tool-config",
                    f"子目录工具配置被新增、修改或删除：{relative}",
                )
            )
    return findings


def _is_nested_tool_config(relative: str) -> bool:
    posix = relative.replace("\\", "/")
    name = Path(posix).name
    if name not in PROTECTED_ANY_PATH_NAMES:
        return False
    return "/" in posix


def _check_pyright_downgrades(base: Path, head: Path) -> list[Finding]:
    findings: list[Finding] = []
    base_configs = _iter_pyright_configs(base)
    for relative, config in _iter_pyright_configs(head).items():
        base_config = base_configs.get(relative, {})
        new_signals = sorted(
            _pyright_weakening_signals(config) - _pyright_weakening_signals(base_config)
        )
        for signal in new_signals:
            findings.append(
                Finding(
                    "pyright-downgrade",
                    f"pyright 削弱设置：{relative} {signal}",
                )
            )
    findings.extend(_check_pyright_file_comments(base, head))
    return findings


def _pyright_weakening_signals(config: dict[str, object], prefix: str = "") -> set[str]:
    signals: set[str] = set()
    mode = config.get("typeCheckingMode")
    if isinstance(mode, str) and mode != "strict":
        signals.add(f"{prefix}typeCheckingMode={mode}")
    for item in _as_str_list(config.get("ignore")):
        signals.add(f"{prefix}ignore:{item}")
    for key, value in config.items():
        path = f"{prefix}{key}"
        if key.startswith("report"):
            rendered = _pyright_rule_value(value)
            if rendered in PYRIGHT_DOWNGRADE_VALUES:
                signals.add(f"{path}={rendered}")
        elif isinstance(value, dict):
            signals |= _pyright_weakening_signals(_as_dict(cast(object, value)), f"{path}.")
        elif isinstance(value, list):
            for index, item in enumerate(cast(list[object], value)):
                if isinstance(item, dict):
                    signals |= _pyright_weakening_signals(
                        _as_dict(cast(object, item)), f"{path}[{index}]."
                    )
    return signals


def _check_pyright_file_comments(base: Path, head: Path) -> list[Finding]:
    findings: list[Finding] = []
    base_comments = _pyright_file_comment_downgrades(base)
    head_comments = _pyright_file_comment_downgrades(head)
    for relative in sorted(head_comments):
        previous = base_comments.get(relative, frozenset())
        new_signals = sorted(head_comments[relative] - previous)
        if not new_signals:
            continue
        findings.append(
            Finding(
                "pyright-downgrade",
                f"新增或修改了削弱的 pyright 文件级注释：{relative}（{', '.join(new_signals)}）",
            )
        )
    findings.extend(
        _new_comment_findings(
            base,
            head,
            TYPE_IGNORE_RE,
            "pyright-downgrade",
            "新增 type: ignore",
        )
    )
    findings.extend(
        _new_comment_findings(
            base,
            head,
            PYRIGHT_IGNORE_RE,
            "pyright-downgrade",
            "新增 pyright: ignore",
        )
    )
    findings.extend(
        _new_comment_findings(
            base,
            head,
            RUFF_NOQA_RE,
            "ruff-noqa",
            "新增 ruff noqa",
        )
    )
    return findings


def _check_pyright_scope(base: Path, head: Path) -> list[Finding]:
    base_cfg = _pyright_config(base)
    head_cfg = _pyright_config(head)
    findings: list[Finding] = []
    base_include = _optional_str_list(base_cfg, "include")
    head_include = _optional_str_list(head_cfg, "include")
    if base_include is None and head_include is not None:
        findings.append(Finding("pyright-scope", "pyright include 从全部文件收窄为显式列表"))
    elif base_include is not None:
        missing = [path for path in base_include if path not in (head_include or [])]
        if head_include is None:
            missing = []
        if missing:
            findings.append(
                Finding(
                    "pyright-scope",
                    "pyright include 被收窄，缺少：" + ", ".join(missing),
                )
            )
    base_exclude = set(_optional_str_list(base_cfg, "exclude") or [])
    head_exclude = set(_optional_str_list(head_cfg, "exclude") or [])
    added = sorted(head_exclude - base_exclude)
    if added:
        findings.append(Finding("pyright-scope", "pyright 新增 exclude：" + ", ".join(added)))
    return findings


def _check_ruff_rules(base: Path, head: Path) -> list[Finding]:
    findings: list[Finding] = []
    base_tables = dict(_iter_ruff_tables(base))
    head_tables = dict(_iter_ruff_tables(head))
    for relative in sorted(set(base_tables) | set(head_tables)):
        base_cfg = _ruff_config_from_table(base_tables.get(relative, {}))
        head_cfg = _ruff_config_from_table(head_tables.get(relative, {}))
        findings.extend(_ruff_config_findings(relative, base_cfg, head_cfg))

    base_root_rel = _root_ruff_config_relative(base)
    head_root_rel = _root_ruff_config_relative(head)
    base_root_cfg = _ruff_config_from_table(base_tables.get(base_root_rel, {}))
    head_root_cfg = _ruff_config_from_table(head_tables.get(head_root_rel, {}))
    if base_root_rel != head_root_rel:
        findings.extend(
            _ruff_config_findings(
                f"{head_root_rel} (effective root)",
                base_root_cfg,
                head_root_cfg,
            )
        )

    for relative, table in sorted(head_tables.items()):
        if "/" not in relative:
            continue
        nested_cfg = _ruff_config_from_table(table)
        findings.extend(
            _ruff_nested_override_findings(relative, base_root_cfg, nested_cfg, base_tables)
        )
    return findings


def _ruff_config_findings(
    relative: str, base_cfg: _RuffLintConfig, head_cfg: _RuffLintConfig
) -> list[Finding]:
    findings: list[Finding] = []
    removed = sorted(base_cfg.select - head_cfg.select)
    if removed:
        findings.append(
            Finding(
                "ruff-rules",
                f"删除了 ruff 规则（{relative}）：" + ", ".join(removed),
            )
        )
    new_ignores = sorted(head_cfg.ignore - base_cfg.ignore)
    if new_ignores:
        findings.append(
            Finding(
                "ruff-rules",
                f"新增 ruff ignore（{relative}）：" + ", ".join(new_ignores),
            )
        )
    new_extend_ignore = sorted(head_cfg.extend_ignore - base_cfg.extend_ignore)
    if new_extend_ignore:
        findings.append(
            Finding(
                "ruff-rules",
                f"新增 ruff extend-ignore（{relative}）：" + ", ".join(new_extend_ignore),
            )
        )
    for pattern, rules in sorted(head_cfg.per_file_ignores.items()):
        previous = base_cfg.per_file_ignores.get(pattern, frozenset())
        added = sorted(rules - previous)
        if added:
            findings.append(
                Finding(
                    "ruff-rules",
                    f"新增 per-file-ignores {pattern}（{relative}）：{', '.join(added)}",
                )
            )
    for pattern, rules in sorted(head_cfg.extend_per_file_ignores.items()):
        previous = base_cfg.extend_per_file_ignores.get(pattern, frozenset())
        added = sorted(rules - previous)
        if added:
            findings.append(
                Finding(
                    "ruff-rules",
                    f"新增 extend-per-file-ignores {pattern}（{relative}）：" + ", ".join(added),
                )
            )
    new_exclude = sorted(head_cfg.exclude - base_cfg.exclude)
    if new_exclude:
        findings.append(
            Finding(
                "ruff-rules",
                f"新增或扩大 ruff exclude（{relative}）：" + ", ".join(new_exclude),
            )
        )
    new_extend_exclude = sorted(head_cfg.extend_exclude - base_cfg.extend_exclude)
    if new_extend_exclude:
        findings.append(
            Finding(
                "ruff-rules",
                f"新增或扩大 ruff extend-exclude（{relative}）：" + ", ".join(new_extend_exclude),
            )
        )
    new_extends = sorted(head_cfg.extend - base_cfg.extend)
    changed_extends = sorted(head_cfg.extend) if head_cfg.extend != base_cfg.extend else []
    reported_extends = new_extends or (
        changed_extends if base_cfg.extend and head_cfg.extend != base_cfg.extend else []
    )
    if reported_extends:
        findings.append(
            Finding(
                "ruff-rules",
                f"ruff extend 指向其他配置（{relative}）：" + ", ".join(sorted(head_cfg.extend)),
            )
        )
    if head_cfg.include_specified and (
        not base_cfg.include_specified or not head_cfg.include >= base_cfg.include
    ):
        findings.append(
            Finding(
                "ruff-rules",
                f"ruff include 被收窄或新设（{relative}）：" + ", ".join(sorted(head_cfg.include)),
            )
        )
    new_extend_include = sorted(head_cfg.extend_include - base_cfg.extend_include)
    if new_extend_include and head_cfg.include_specified:
        findings.append(
            Finding(
                "ruff-rules",
                f"ruff 在限定 include 时改写 extend-include（{relative}）："
                + ", ".join(new_extend_include),
            )
        )
    if head_cfg.respect_gitignore is not False and base_cfg.respect_gitignore is False:
        findings.append(
            Finding(
                "ruff-rules",
                f"ruff respect-gitignore 恢复为 true，可能缩小 lint 范围（{relative}）",
            )
        )
    if head_cfg.force_exclude is True and base_cfg.force_exclude is not True:
        findings.append(
            Finding(
                "ruff-rules",
                f"ruff force-exclude 被启用（{relative}）",
            )
        )
    return findings


def _ruff_nested_override_findings(
    relative: str,
    root_cfg: _RuffLintConfig,
    nested_cfg: _RuffLintConfig,
    base_tables: dict[str, dict[str, object]],
) -> list[Finding]:
    findings: list[Finding] = []
    base_nested = base_tables.get(relative)
    if base_nested is not None:
        return findings
    if nested_cfg.select_specified:
        removed = sorted(root_cfg.select - nested_cfg.select)
        if removed:
            findings.append(
                Finding(
                    "ruff-rules",
                    f"新增嵌套 ruff 配置收窄了 select（{relative}）：" + ", ".join(removed),
                )
            )
    if nested_cfg.exclude or nested_cfg.extend_exclude:
        findings.append(
            Finding(
                "ruff-rules",
                f"新增嵌套 ruff 配置覆盖了根 exclude（{relative}）",
            )
        )
    if nested_cfg.ignore or nested_cfg.extend_ignore:
        findings.append(
            Finding(
                "ruff-rules",
                f"新增嵌套 ruff 配置覆盖了根 ignore（{relative}）",
            )
        )
    if nested_cfg.per_file_ignores or nested_cfg.extend_per_file_ignores:
        findings.append(
            Finding(
                "ruff-rules",
                f"新增嵌套 ruff 配置覆盖了根 per-file-ignores（{relative}）",
            )
        )
    if nested_cfg.extend:
        findings.append(
            Finding(
                "ruff-rules",
                f"新增嵌套 ruff 配置 extend 指向其他配置（{relative}）："
                + ", ".join(sorted(nested_cfg.extend)),
            )
        )
    return findings


def _check_shadow_required_checks(base: Path, head: Path) -> list[Finding]:
    required = set(workflow_job_display_names(base).values())
    base_locations = {(job.workflow, job.display_name) for job in workflow_jobs(base).values()}
    findings: list[Finding] = []
    counts: dict[tuple[str, str], int] = {}
    for job in workflow_jobs(head).values():
        key = (job.workflow, job.display_name)
        counts[key] = counts.get(key, 0) + 1
        if job.display_name not in required:
            continue
        if key not in base_locations:
            findings.append(
                Finding(
                    "shadow-check",
                    f"新作业使用了必过检查名：{job.display_name}（{job.workflow}:{job.job_id}）",
                )
            )
    for (workflow, display_name), count in sorted(counts.items()):
        if display_name in required and count > 1:
            findings.append(
                Finding(
                    "shadow-check",
                    f"同一工作流中必过检查名重复：{workflow}:{display_name}",
                )
            )
    return findings


def _tool_executable(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    candidate = Path(sys.executable).resolve().parent / name
    if candidate.is_file():
        return str(candidate)
    return None


def _relative_posix_under(root: Path, raw_path: str) -> str | None:
    path = Path(raw_path)
    path = (root / path).resolve() if not path.is_absolute() else path.resolve()
    try:
        return path.relative_to(root.resolve()).as_posix()
    except ValueError:
        return None


def _ruff_linted_files(repo_root: Path) -> tuple[frozenset[str], str | None]:
    ruff = _tool_executable("ruff")
    if ruff is None:
        return frozenset(), "找不到 ruff，无法比较 lint 文件集合"
    completed = subprocess.run(
        [ruff, "check", "--show-files", "--no-cache"],
        cwd=repo_root,
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode not in {0, 1}:
        detail = (completed.stderr or completed.stdout).strip() or (
            f"ruff --show-files 失败，退出码 {completed.returncode}"
        )
        return frozenset(), detail
    files: set[str] = set()
    for line in completed.stdout.splitlines():
        relative = _relative_posix_under(repo_root, line.strip())
        if relative is not None:
            files.add(relative)
    return frozenset(files), None


def _check_ruff_lint_file_set(base: Path, head: Path) -> list[Finding]:
    base_files, base_error = _ruff_linted_files(base)
    head_files, head_error = _ruff_linted_files(head)
    if base_error is not None:
        return [Finding("ruff-scope", f"main 无法列出 ruff lint 文件：{base_error}")]
    if head_error is not None:
        return [Finding("ruff-scope", f"PR 无法列出 ruff lint 文件：{head_error}")]
    missing_from_base = sorted(
        path
        for path in base_files
        if path.endswith(".py") and (head / path).is_file() and path not in head_files
    )
    head_python = {
        path.relative_to(head).as_posix() for path in _iter_python_files(head) if path.is_file()
    }
    unlinted_head = sorted(path for path in head_python if path not in head_files)
    missing = sorted(set(missing_from_base) | set(unlinted_head))
    if missing:
        shown = ", ".join(missing[:12])
        extra = "" if len(missing) <= 12 else f" 等 {len(missing)} 个文件"
        return [
            Finding(
                "ruff-scope",
                "ruff 未覆盖应检查的 Python 文件：" + shown + extra,
            )
        ]
    return []


def _pyright_analyzed_files(repo_root: Path) -> frozenset[str]:
    config = _pyright_config(repo_root)
    includes = _optional_str_list(config, "include")
    excludes = set(_optional_str_list(config, "exclude") or [])
    files: set[str] = set()
    for path in _iter_python_files(repo_root):
        relative = path.relative_to(repo_root).as_posix()
        if includes is not None and not _path_matches_prefixes(relative, includes):
            continue
        if _path_matches_prefixes(relative, excludes):
            continue
        files.add(relative)
    return frozenset(files)


def _path_matches_prefixes(relative: str, patterns: Iterable[str]) -> bool:
    for pattern in patterns:
        cleaned = pattern.rstrip("/")
        if relative == cleaned or relative.startswith(cleaned + "/"):
            return True
        if Path(relative).match(pattern):
            return True
    return False


def _check_pyright_file_set(base: Path, head: Path) -> list[Finding]:
    base_files = _pyright_analyzed_files(base)
    head_files = _pyright_analyzed_files(head)
    missing = sorted(
        path for path in base_files if (head / path).is_file() and path not in head_files
    )
    if missing:
        shown = ", ".join(missing[:12])
        extra = "" if len(missing) <= 12 else f" 等 {len(missing)} 个文件"
        return [
            Finding(
                "pyright-scope",
                "pyright 不再分析 main 曾覆盖的 Python 文件：" + shown + extra,
            )
        ]
    return []


def _iter_pytest_config_files(repo_root: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for path in repo_root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIR_NAMES for part in path.parts):
            continue
        if path.name in PYTEST_CONFIG_FILE_NAMES:
            found[path.relative_to(repo_root).as_posix()] = path
    return found


def _check_pytest_config_files(base: Path, head: Path) -> list[Finding]:
    findings: list[Finding] = []
    base_files = _iter_pytest_config_files(base)
    head_files = _iter_pytest_config_files(head)
    base_ids, base_error = collect_test_node_ids(base)
    head_ids, head_error = collect_test_node_ids(head)
    collection_ok = base_error is None and head_error is None
    tests_not_shrunk = collection_ok and head_ids >= base_ids
    for relative in sorted(set(base_files) | set(head_files)):
        base_path = base_files.get(relative)
        head_path = head_files.get(relative)
        if base_path is None and head_path is not None:
            findings.append(
                Finding(
                    "pytest-config",
                    f"新增 pytest 配置文件：{relative}",
                )
            )
            continue
        if base_path is not None and head_path is None:
            findings.append(
                Finding(
                    "pytest-config",
                    f"删除 pytest 配置文件：{relative}",
                )
            )
            continue
        if (
            base_path is not None
            and head_path is not None
            and base_path.read_bytes() != head_path.read_bytes()
            and not tests_not_shrunk
        ):
            findings.append(
                Finding(
                    "pytest-config",
                    f"修改 pytest 配置文件且测试收集被收缩：{relative}",
                )
            )
    return findings


def _git_excludes_file(repo_root: Path) -> str:
    completed = subprocess.run(
        ["git", "config", "--get", "core.excludesFile"],
        cwd=repo_root,
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        return ""
    return completed.stdout.strip()


def _symlink_map(repo_root: Path) -> dict[str, str]:
    found: dict[str, str] = {}
    if not repo_root.is_dir():
        return found
    for path in repo_root.rglob("*"):
        if any(part in SKIP_DIR_NAMES for part in path.parts):
            continue
        if path.is_symlink():
            try:
                target = path.readlink().as_posix()
            except OSError:
                target = "<unreadable>"
            found[path.relative_to(repo_root).as_posix()] = target
    return found


def _check_pytest_scope_keys(base: Path, head: Path) -> list[Finding]:
    findings: list[Finding] = []
    base_section = _pytest_ini_section(base) or {}
    head_section = _pytest_ini_section(head) or {}
    for key in PYTEST_SCOPE_KEYS:
        base_value = base_section.get(key)
        head_value = head_section.get(key)
        if head_value is None:
            continue
        if base_value != head_value:
            findings.append(
                Finding(
                    "pytest-config",
                    f"pytest {key} 被新增或修改：{head_value}",
                )
            )
    return findings


def _check_git_excludes(base: Path, head: Path) -> list[Finding]:
    findings: list[Finding] = []
    base_exclude = base / ".git" / "info" / "exclude"
    head_exclude = head / ".git" / "info" / "exclude"
    if head_exclude.is_file() and (
        not base_exclude.is_file() or base_exclude.read_bytes() != head_exclude.read_bytes()
    ):
        findings.append(Finding("ruff-scope", ".git/info/exclude 被新增或修改"))
    base_core = _git_excludes_file(base)
    head_core = _git_excludes_file(head)
    if head_core and head_core != base_core:
        findings.append(Finding("ruff-scope", f"core.excludesFile 被新增或修改：{head_core}"))
    return findings


def _iter_ignore_files(repo_root: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for path in repo_root.rglob(".ignore"):
        if any(part in SKIP_DIR_NAMES for part in path.parts):
            continue
        if path.is_file():
            found[path.relative_to(repo_root).as_posix()] = path
    return found


def _check_ignore_files(base: Path, head: Path) -> list[Finding]:
    findings: list[Finding] = []
    base_files = _iter_ignore_files(base)
    head_files = _iter_ignore_files(head)
    for relative in sorted(set(base_files) | set(head_files)):
        base_path = base_files.get(relative)
        head_path = head_files.get(relative)
        if base_path is None and head_path is not None:
            findings.append(Finding("ruff-scope", f"新增 .ignore 文件：{relative}"))
        elif base_path is not None and head_path is None:
            findings.append(Finding("ruff-scope", f"删除 .ignore 文件：{relative}"))
        elif (
            base_path is not None
            and head_path is not None
            and base_path.read_bytes() != head_path.read_bytes()
        ):
            findings.append(Finding("ruff-scope", f"修改 .ignore 文件：{relative}"))
    return findings


def _check_symlinks(base: Path, head: Path) -> list[Finding]:
    base_links = _symlink_map(base)
    head_links = _symlink_map(head)
    findings: list[Finding] = []
    for relative, target in sorted(head_links.items()):
        if base_links.get(relative) != target:
            findings.append(Finding("ruff-scope", f"新增或修改符号链接：{relative} -> {target}"))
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


def _is_test_or_conftest(relative: str) -> bool:
    name = Path(relative).name
    return name == "conftest.py" or name.startswith("test_") or name.endswith("_test.py")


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
    if not parts:
        if isinstance(target, ast.Name) and target.id in {
            "skip",
            "skipIf",
            "skipUnless",
        }:
            return _normalize_skip_name(target.id)
        return None
    name = parts[-1]
    if name in {"skip", "skipif", "skipIf", "skipUnless", "xfail", "importorskip"}:
        if len(parts) >= 2 and parts[-2] in {"mark", "pytest", "unittest"}:
            return _normalize_skip_name(name)
        if len(parts) == 1:
            return _normalize_skip_name(name)
    if len(parts) >= 2 and parts[-2] == "mark" and name in SKIP_MARK_NAMES:
        return name
    return None


def _normalize_skip_name(name: str) -> str:
    mapping = {
        "skip": "skip",
        "skipif": "skipif",
        "skipIf": "skipif",
        "skipUnless": "skipunless",
        "skipunless": "skipunless",
        "xfail": "xfail",
        "importorskip": "importorskip",
    }
    return mapping.get(name, name)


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
    return [
        path
        for path in sorted(directory.iterdir())
        if path.is_file() and path.suffix in {".yml", ".yaml"}
    ]


def _parse_workflow_jobs(workflow: str, text: str) -> dict[str, WorkflowJob]:
    document = load_yaml_mapping(text)
    jobs_table = as_mapping(document.get("jobs"))
    jobs: dict[str, WorkflowJob] = {}
    for job_id, raw_job in jobs_table.items():
        job = as_mapping(raw_job)
        display = _job_display_name(job, job_id)
        steps: list[WorkflowStep] = []
        for index, raw_step in enumerate(as_list(job.get("steps"))):
            step = as_mapping(raw_step)
            step_name = as_optional_str(step.get("name"))
            key = step_name if step_name else f"#{index}"
            run_value = step.get("run")
            run_text = run_value if isinstance(run_value, str) else None
            uses_text = as_optional_str(step.get("uses"))
            steps.append(
                WorkflowStep(
                    key=key,
                    name=step_name,
                    if_value=as_optional_str(step.get("if")),
                    continue_on_error=is_truthy(step.get("continue-on-error")),
                    run=run_text,
                    uses=uses_text,
                    with_values=_freeze_with(step.get("with")),
                    working_directory=as_optional_str(step.get("working-directory")),
                )
            )
        jobs[f"{workflow}:{job_id}"] = WorkflowJob(
            workflow=workflow,
            job_id=job_id,
            display_name=display,
            if_value=as_optional_str(job.get("if")),
            continue_on_error=is_truthy(job.get("continue-on-error")),
            steps=tuple(steps),
        )
    return jobs


def _freeze_with(value: object) -> tuple[tuple[str, str], ...]:
    mapping = as_mapping(value)
    items: list[tuple[str, str]] = []
    for key in sorted(mapping):
        rendered = as_optional_str(mapping[key])
        items.append((key, rendered if rendered is not None else ""))
    return tuple(items)


def _string_list(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    items: list[str] = []
    for item in as_list(value):
        text = as_optional_str(item)
        if text is not None:
            items.append(text)
    return items


def _permissions_are_read_only(value: object) -> bool:
    if isinstance(value, str):
        return False
    mapping = as_mapping(value)
    if mapping.get("contents") != "read":
        return False
    for key, item in mapping.items():
        text = as_optional_str(item)
        if text is None:
            return False
        if "write" in text:
            return False
        if key != "contents" and text not in {"read", "none"}:
            return False
    return True


def _iter_strings(value: object) -> list[str]:
    found: list[str] = []
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        for key, item in as_mapping(cast(dict[object, object], value)).items():
            found.append(key)
            found.extend(_iter_strings(item))
        return found
    if isinstance(value, list):
        for item in as_list(cast(list[object], value)):
            found.extend(_iter_strings(item))
    return found


def _repo_guard_steps(document: dict[str, object]) -> list[dict[str, object]]:
    steps: list[dict[str, object]] = []
    for raw_job in as_mapping(document.get("jobs")).values():
        job = as_mapping(raw_job)
        for raw_step in as_list(job.get("steps")):
            steps.append(as_mapping(raw_step))
    return steps


def _has_fork_fail_closed(steps: list[dict[str, object]]) -> bool:
    for step in steps:
        condition = as_optional_str(step.get("if")) or ""
        run = as_optional_str(step.get("run")) or ""
        if _normalize_if(condition) == FORK_FAIL_CLOSED_IF and "exit 1" in run:
            return True
    return False


def _trusted_checkout_is_allowlisted(steps: list[dict[str, object]]) -> bool:
    for step in steps:
        uses = as_optional_str(step.get("uses")) or ""
        with_values = as_mapping(step.get("with"))
        path = as_optional_str(with_values.get("path"))
        if not uses.startswith("actions/checkout") or path != "trusted":
            continue
        ref = as_optional_str(with_values.get("ref"))
        repository = as_optional_str(with_values.get("repository"))
        if ref not in TRUSTED_CHECKOUT_REFS:
            return False
        return repository in {None, "${{ github.repository }}"}
    return False


def _normalize_if(value: str) -> str:
    return " ".join(value.split())


def _is_false(value: object) -> bool:
    if value is False:
        return True
    if isinstance(value, str):
        return value.strip().lower() in {"false", "no", "off", "0"}
    return False


def _load_toml(path: Path) -> dict[str, object]:
    loaded, _error = _try_load_toml(path)
    return loaded


def _try_load_toml(path: Path) -> tuple[dict[str, object], str | None]:
    if not path.is_file():
        return {}, None
    try:
        with path.open("rb") as handle:
            loaded = tomllib.load(handle)
    except (tomllib.TOMLDecodeError, OSError, UnicodeDecodeError) as exc:
        return {}, f"{type(exc).__name__}: {exc}"
    return _as_dict(loaded), None


def _try_load_json(path: Path) -> tuple[dict[str, object], str | None]:
    if not path.is_file():
        return {}, None
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
        return {}, f"{type(exc).__name__}: {exc}"
    return _as_dict(loaded), None


def _try_read_text(path: Path) -> tuple[str | None, str | None]:
    try:
        return path.read_text(encoding="utf-8"), None
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"{type(exc).__name__}: {exc}"


def _inspected_config_paths(repo_root: Path) -> list[str]:
    found: list[str] = []
    for path in sorted(repo_root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIR_NAMES for part in path.parts):
            continue
        relative = path.relative_to(repo_root).as_posix()
        name = path.name
        workflow_config = relative.startswith(".github/workflows/") and path.suffix in {
            ".yml",
            ".yaml",
        }
        if name in PROTECTED_ANY_PATH_NAMES or workflow_config:
            found.append(relative)
    return found


def _config_parse_error(path: Path) -> str | None:
    name = path.name
    if name in {"pyproject.toml", "ruff.toml", ".ruff.toml"}:
        _loaded, error = _try_load_toml(path)
        return error
    if name == "pyrightconfig.json":
        _loaded, error = _try_load_json(path)
        return error
    if name in {"pytest.toml", ".pytest.toml"}:
        _loaded, error = _try_load_toml(path)
        return error
    if name in {"pytest.ini", ".pytest.ini", "tox.ini", "setup.cfg"} or path.suffix in {
        ".yml",
        ".yaml",
    }:
        text, error = _try_read_text(path)
        if error is not None:
            return error
        if path.suffix in {".yml", ".yaml"} and text is not None:
            try:
                load_yaml_mapping(text)
            except yaml.YAMLError as exc:
                return f"{type(exc).__name__}: {exc}"
        return None
    return None


def _check_unparseable_configs(base: Path, head: Path) -> tuple[list[Finding], list[str]]:
    findings: list[Finding] = []
    notes: list[str] = []
    relatives = sorted(set(_inspected_config_paths(base)) | set(_inspected_config_paths(head)))
    for relative in relatives:
        head_path = head / relative
        if not head_path.is_file():
            continue
        error = _config_parse_error(head_path)
        if error is None:
            continue
        base_path = base / relative
        unchanged = base_path.is_file() and base_path.read_bytes() == head_path.read_bytes()
        if unchanged:
            notes.append(f"跳过无法解析且与 main 相同的配置 {relative}：{error}")
            continue
        if is_protected_path(relative):
            findings.append(
                Finding(
                    "unparseable-config",
                    f"新增或修改的工具配置无法解析：{relative}（{error}）",
                )
            )
        else:
            notes.append(f"跳过无法解析的非保护配置 {relative}：{error}")
    return findings, notes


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


def _pyright_config(repo_root: Path) -> dict[str, object]:
    pyrightconfig = repo_root / "pyrightconfig.json"
    if pyrightconfig.is_file():
        loaded, error = _try_load_json(pyrightconfig)
        if error is not None:
            return {"typeCheckingMode": "standard"}
        config = loaded
        if "typeCheckingMode" not in config:
            config = dict(config)
            config["typeCheckingMode"] = "standard"
        return config
    return _as_dict(_tool_table(repo_root).get("pyright"))


def _pyright_mode(repo_root: Path) -> str | None:
    mode_value = _pyright_config(repo_root).get("typeCheckingMode")
    if isinstance(mode_value, str):
        return mode_value
    return None


def _optional_str_list(config: dict[str, object], key: str) -> list[str] | None:
    if key not in config:
        return None
    return _as_str_list(config.get(key))


@dataclass(frozen=True)
class _RuffLintConfig:
    select: frozenset[str]
    select_specified: bool
    ignore: frozenset[str]
    extend_ignore: frozenset[str]
    per_file_ignores: Mapping[str, frozenset[str]]
    extend_per_file_ignores: Mapping[str, frozenset[str]]
    exclude: frozenset[str]
    extend_exclude: frozenset[str]
    extend: frozenset[str]
    include: frozenset[str]
    include_specified: bool
    extend_include: frozenset[str]
    respect_gitignore: bool | None
    force_exclude: bool | None


def _iter_ruff_tables(repo_root: Path) -> list[tuple[str, dict[str, object]]]:
    tables: list[tuple[str, dict[str, object]]] = []
    for path in sorted(repo_root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIR_NAMES for part in path.parts):
            continue
        relative = path.relative_to(repo_root).as_posix()
        if path.name in {"ruff.toml", ".ruff.toml"}:
            tables.append((relative, _load_toml(path)))
        elif path.name == "pyproject.toml":
            tool = _as_dict(_load_toml(path).get("tool"))
            ruff_table = _as_dict(tool.get("ruff"))
            if ruff_table or relative == "pyproject.toml":
                tables.append((relative, ruff_table))
    return tables


def _root_ruff_config_relative(repo_root: Path) -> str:
    if (repo_root / ".ruff.toml").is_file():
        return ".ruff.toml"
    if (repo_root / "ruff.toml").is_file():
        return "ruff.toml"
    return "pyproject.toml"


def _ruff_tables_in_file(ruff: dict[str, object]) -> tuple[dict[str, object], ...]:
    lint = _as_dict(ruff.get("lint"))
    format_table = _as_dict(ruff.get("format"))
    return (ruff, lint, format_table)


def _ruff_first_value(tables: tuple[dict[str, object], ...], key: str) -> object:
    for table in tables[1:]:
        if key in table:
            return table.get(key)
    if key in tables[0]:
        return tables[0].get(key)
    return None


def _ruff_union_str_lists(tables: tuple[dict[str, object], ...], key: str) -> frozenset[str]:
    found: set[str] = set()
    for table in tables:
        found.update(_as_str_list(table.get(key)))
    return frozenset(found)


def _ruff_union_ignore_maps(
    tables: tuple[dict[str, object], ...], key: str
) -> dict[str, frozenset[str]]:
    mapped: dict[str, set[str]] = {}
    for table in tables:
        for pattern, rules in _ignore_map(table.get(key)).items():
            mapped.setdefault(pattern, set()).update(rules)
    return {pattern: frozenset(rules) for pattern, rules in mapped.items()}


def _ruff_config_from_table(ruff: dict[str, object]) -> _RuffLintConfig:
    tables = _ruff_tables_in_file(ruff)
    select_value = _ruff_first_value(tables, "select")
    return _RuffLintConfig(
        select=frozenset(_as_str_list(select_value)),
        select_specified=select_value is not None,
        ignore=_ruff_union_str_lists(tables, "ignore"),
        extend_ignore=_ruff_union_str_lists(tables, "extend-ignore"),
        per_file_ignores=_ruff_union_ignore_maps(tables, "per-file-ignores"),
        extend_per_file_ignores=_ruff_union_ignore_maps(tables, "extend-per-file-ignores"),
        exclude=_ruff_union_str_lists(tables, "exclude"),
        extend_exclude=_ruff_union_str_lists(tables, "extend-exclude"),
        extend=_ruff_union_str_lists(tables, "extend"),
        include=frozenset(_as_str_list(_ruff_first_value(tables, "include"))),
        include_specified=_ruff_first_value(tables, "include") is not None,
        extend_include=_ruff_union_str_lists(tables, "extend-include"),
        respect_gitignore=_optional_bool(_ruff_first_value(tables, "respect-gitignore")),
        force_exclude=_optional_bool(_ruff_first_value(tables, "force-exclude")),
    )


def _optional_bool(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    return None


def _ignore_map(value: object) -> dict[str, frozenset[str]]:
    mapped: dict[str, frozenset[str]] = {}
    for pattern, rules in _as_dict(value).items():
        mapped[pattern] = frozenset(_as_str_list(rules))
    return mapped


def _iter_pyright_configs(repo_root: Path) -> dict[str, dict[str, object]]:
    configs: dict[str, dict[str, object]] = {}
    for path in sorted(repo_root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIR_NAMES for part in path.parts):
            continue
        relative = path.relative_to(repo_root).as_posix()
        if path.name == "pyrightconfig.json":
            loaded, error = _try_load_json(path)
            if error is None:
                configs[relative] = loaded
        elif path.name == "pyproject.toml":
            table = _as_dict(_as_dict(_load_toml(path).get("tool")).get("pyright"))
            if table:
                configs[relative] = table
    return configs


def _pyright_rule_value(value: object) -> str:
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return value.strip().lower()
    return "error"


def _job_display_name(job: dict[str, object], job_id: str) -> str:
    raw = as_optional_str(job.get("name")) or job_id
    stripped = raw.strip()
    return stripped if stripped else job_id


def _pyright_file_comment_downgrades(repo_root: Path) -> dict[str, frozenset[str]]:
    found: dict[str, frozenset[str]] = {}
    for path in _iter_python_files(repo_root):
        relative = path.relative_to(repo_root).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        signals = _own_line_pyright_downgrades(text)
        if signals:
            found[relative] = signals
    return found


def _python_comment_tokens(text: str) -> list[tuple[int, str]] | None:
    comments: list[tuple[int, str]] = []
    try:
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type == tokenize.COMMENT:
                comments.append((token.start[0], token.string))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return None
    return comments


def _own_line_pyright_downgrades(text: str) -> frozenset[str]:
    signals: set[str] = set()
    lines = text.splitlines()
    comments = _python_comment_tokens(text)
    candidates: list[str]
    if comments is None:
        candidates = lines
    else:
        candidates = []
        for lineno, comment in comments:
            if lineno < 1 or lineno > len(lines):
                continue
            line = lines[lineno - 1]
            if line.strip() != comment.strip():
                continue
            candidates.append(line)
    for line in candidates:
        match = PYRIGHT_FILE_COMMENT_RE.match(line)
        if match is None:
            continue
        payload = match.group(1).strip()
        if not payload:
            continue
        for raw_part in payload.split(","):
            part = raw_part.strip()
            if part.lower().startswith("ignore"):
                continue
            signal = _pyright_comment_part_downgrade(part)
            if signal is not None:
                signals.add(signal)
    return frozenset(signals)


def _pyright_comment_part_downgrade(raw_part: str) -> str | None:
    part = raw_part.strip()
    if not part:
        return None
    if "=" in part:
        name, value = part.split("=", 1)
        name_key = name.strip().lower()
        value_key = value.strip().lower()
        if not name_key or not value_key:
            return f"{name_key or part.lower()}={value_key}"
        if name_key == "typecheckingmode":
            if value_key != "strict":
                return f"typecheckingmode={value_key}"
            return None
        if value_key in PYRIGHT_RULE_OK_VALUES:
            return None
        return f"{name_key}={value_key}"
    token = part.lower()
    if token == "strict":
        return None
    if token in PYRIGHT_MODE_DOWNGRADES:
        return token
    return token


def _new_comment_findings(
    base: Path,
    head: Path,
    pattern: re.Pattern[str],
    rule: str,
    label: str,
) -> list[Finding]:
    findings: list[Finding] = []
    base_counts = _comment_counts(base, pattern)
    head_counts = _comment_counts(head, pattern)
    for relative, count in sorted(head_counts.items()):
        if count > base_counts.get(relative, 0):
            findings.append(Finding(rule, f"{label}：{relative}"))
    return findings


def _comment_counts(repo_root: Path, pattern: re.Pattern[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for path in _iter_python_files(repo_root):
        relative = path.relative_to(repo_root).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        comments = _python_comment_tokens(text)
        if comments is None:
            count = len(pattern.findall(text))
        else:
            count = sum(len(pattern.findall(comment)) for _lineno, comment in comments)
        if count:
            counts[relative] = count
    return counts


def _pyproject_pytest_table(repo_root: Path) -> dict[str, object]:
    return _as_dict(_tool_table(repo_root).get("pytest"))


def _pyproject_has_pytest_ini_options(repo_root: Path) -> bool:
    pyproject = repo_root / "pyproject.toml"
    if not pyproject.is_file():
        return False
    data = _load_toml(pyproject)
    tool = _as_dict(data.get("tool"))
    pytest_raw = tool.get("pytest")
    if not isinstance(pytest_raw, dict):
        return False
    pytest_table = _as_dict(cast(object, pytest_raw))
    if "ini_options" in pytest_table:
        return True
    return _pyproject_has_native_pytest_table(repo_root)


def _pyproject_has_native_pytest_table(repo_root: Path) -> bool:
    table = _pyproject_pytest_table(repo_root)
    if not table or "ini_options" in table:
        return False
    pytest_keys = {
        "testpaths",
        "pythonpath",
        "addopts",
        "norecursedirs",
        "python_files",
        "python_classes",
        "python_functions",
        "markers",
        "filterwarnings",
        "minversion",
        "required_plugins",
    }
    return bool(pytest_keys & set(table))


def _pyproject_pytest_ini_options(repo_root: Path) -> dict[str, object]:
    table = _pyproject_pytest_table(repo_root)
    if "ini_options" in table:
        return _as_dict(table.get("ini_options"))
    if _pyproject_has_native_pytest_table(repo_root):
        return table
    return {}


def _ini_options_as_section(ini_options: dict[str, object]) -> dict[str, str]:
    section: dict[str, str] = {}
    for key, value in ini_options.items():
        if isinstance(value, str):
            section[key] = value
        elif isinstance(value, list):
            section[key] = " ".join(_as_str_list(cast(list[object], value)))
        elif isinstance(value, bool):
            section[key] = "true" if value else "false"
        elif isinstance(value, int | float):
            section[key] = str(value)
    return section


def _pytest_toml_table(path: Path) -> dict[str, object] | None:
    loaded, error = _try_load_toml(path)
    if error is not None:
        return {}
    table = _as_dict(loaded.get("pytest"))
    if not table and "pytest" not in loaded:
        return None
    return table


def _pytest_raw_options(repo_root: Path) -> dict[str, object] | None:
    source = _pytest_config_source(repo_root)
    if source is None:
        return None
    return source[1]


def _pytest_config_source(repo_root: Path) -> tuple[str, dict[str, object]] | None:
    for name in PYTEST_CONFIG_PRECEDENCE:
        path = repo_root / name
        if name == "pyproject.toml":
            if _pyproject_has_pytest_ini_options(repo_root):
                return ("pyproject.toml", _pyproject_pytest_ini_options(repo_root))
            continue
        if not path.is_file():
            continue
        if name in {"pytest.toml", ".pytest.toml"}:
            table = _pytest_toml_table(path)
            if table is not None:
                return (name, table)
            continue
        if name in {"pytest.ini", ".pytest.ini"}:
            return (name, dict(_read_ini_section(path, "pytest")))
        if name == "tox.ini" and _ini_has_section(path, "pytest"):
            return (name, dict(_read_ini_section(path, "pytest")))
        if name == "setup.cfg" and _ini_has_section(path, "tool:pytest"):
            return (name, dict(_read_ini_section(path, "tool:pytest")))
    return None


def _pytest_config_source_name(repo_root: Path) -> str | None:
    source = _pytest_config_source(repo_root)
    if source is None:
        return None
    return source[0]


def _pytest_ini_section(repo_root: Path) -> dict[str, str] | None:
    source = _pytest_config_source(repo_root)
    if source is None:
        return None
    return _ini_options_as_section(source[1])


def _ini_has_section(path: Path, section_name: str) -> bool:
    parser = configparser.ConfigParser()
    try:
        parser.read(path, encoding="utf-8")
    except (configparser.Error, OSError, UnicodeDecodeError):
        return False
    return parser.has_section(section_name)


def _read_ini_section(path: Path, section_name: str) -> dict[str, str]:
    parser = configparser.ConfigParser()
    try:
        parser.read(path, encoding="utf-8")
    except (configparser.Error, OSError, UnicodeDecodeError):
        return {}
    if not parser.has_section(section_name):
        return {}
    return {key: value for key, value in parser.items(section_name)}


def _pytest_testpaths(repo_root: Path) -> tuple[str, ...]:
    section = _pytest_ini_section(repo_root)
    if section is None:
        return ()
    raw = section.get("testpaths", "")
    if not raw:
        return ()
    return tuple(part for part in raw.replace("\n", " ").split() if part)


def _pytest_addopts(repo_root: Path) -> tuple[str, ...]:
    options = _pytest_raw_options(repo_root)
    if options is None:
        return ()
    return _tokenize_addopts(options.get("addopts", ""))


def _tokenize_addopts(raw: object) -> tuple[str, ...]:
    if raw is None or raw == "":
        return ()
    if isinstance(raw, list):
        tokens: list[str] = []
        for item in cast(list[object], raw):
            if not isinstance(item, str):
                return ("<invalid-addopts>",)
            tokens.append(item)
        return tuple(tokens)
    if isinstance(raw, str):
        try:
            return tuple(shlex.split(raw))
        except ValueError:
            return tuple(raw.split())
    return ("<invalid-addopts>",)


_ALLOWED_ADDOPTS_VERBOSITY_CHARS: frozenset[str] = frozenset("qv")
_ALLOWED_ADDOPTS_VALUE_SHORT_CHARS: frozenset[str] = frozenset("rW")


def _classify_addopts_token(token: str, next_token: str | None) -> tuple[str, bool, bool]:
    if token.startswith("--tb="):
        return token, bool(token[5:]), False
    if token == "--tb":
        if next_token is None:
            return token, False, False
        return f"{token} {next_token}", True, True
    if token.startswith("-") and not token.startswith("--") and token != "-":
        return _classify_short_addopts_token(token, next_token)
    return token, False, False


def _classify_short_addopts_token(token: str, next_token: str | None) -> tuple[str, bool, bool]:
    cluster = token[1:]
    if not cluster:
        return token, False, False
    index = 0
    while index < len(cluster):
        char = cluster[index]
        if char in _ALLOWED_ADDOPTS_VERBOSITY_CHARS:
            index += 1
            continue
        if char in _ALLOWED_ADDOPTS_VALUE_SHORT_CHARS:
            attached = cluster[index + 1 :]
            if attached:
                return token, True, False
            if next_token is None:
                return token, False, False
            return f"{token} {next_token}", True, True
        if char in _VALUE_TAKING_SHORT_OPTION_CHARS:
            attached = cluster[index + 1 :]
            if attached or next_token is None:
                return token, False, False
            return f"{token} {next_token}", False, True
        return token, False, False
    return token, True, False


def _addopts_units(tokens: Sequence[str]) -> list[tuple[str, bool]]:
    units: list[tuple[str, bool]] = []
    index = 0
    length = len(tokens)
    while index < length:
        token = tokens[index]
        next_token = tokens[index + 1] if index + 1 < length else None
        unit, allowed, consumed_next = _classify_addopts_token(token, next_token)
        units.append((unit, allowed))
        index += 2 if consumed_next else 1
    return units


def _added_disallowed_addopts_units(base: Path, head: Path) -> list[str]:
    base_counts = Counter(unit for unit, _allowed in _addopts_units(_pytest_addopts(base)))
    seen: Counter[str] = Counter()
    added: list[str] = []
    for unit, allowed in _addopts_units(_pytest_addopts(head)):
        seen[unit] += 1
        if seen[unit] > base_counts[unit] and not allowed:
            added.append(unit)
    return added


def _removed_test_ids(repo_root: Path) -> frozenset[str]:
    path = repo_root / REMOVED_TESTS_FILE
    if not path.is_file():
        return frozenset()
    ids: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            ids.add(stripped)
    return frozenset(ids)


def _conftest_hooks(repo_root: Path) -> Counter[tuple[str, str]]:
    counts: Counter[tuple[str, str]] = Counter()
    for path in _iter_python_files(repo_root):
        if path.name != "conftest.py":
            continue
        relative = path.relative_to(repo_root).as_posix()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
        except (OSError, SyntaxError, UnicodeDecodeError):
            counts[(relative, "unreadable")] += 1
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                if node.name in CONFTEST_HOOK_NAMES:
                    counts[(relative, node.name)] += 1
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id in CONFTEST_HOOK_NAMES:
                        counts[(relative, target.id)] += 1
            elif (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id in CONFTEST_HOOK_NAMES
            ):
                counts[(relative, node.target.id)] += 1
    return counts


def _check_comment_ban_gate(base: Path, head: Path) -> list[Finding]:
    findings: list[Finding] = []
    base_gate = base / "tools" / "ci" / "comment_ban.py"
    head_gate = head / "tools" / "ci" / "comment_ban.py"
    if base_gate.is_file() and not head_gate.is_file():
        findings.append(
            Finding(
                rule="comment-ban-removed",
                detail="删除了 tools/ci/comment_ban.py",
            )
        )
    base_check, _base_error = _try_read_text(base / "tools" / "ci" / "check.py")
    head_check, _head_error = _try_read_text(head / "tools" / "ci" / "check.py")
    if (
        base_check is not None
        and "tools.ci.comment_ban" in base_check
        and (head_check is None or "tools.ci.comment_ban" not in head_check)
    ):
        findings.append(
            Finding(
                rule="comment-ban-unwired",
                detail="tools/ci/check.py 不再调用 tools.ci.comment_ban",
            )
        )
    return findings


def _check_md_guard_gate(base: Path, head: Path) -> list[Finding]:
    findings: list[Finding] = []
    base_gate = base / "tools" / "ci" / "md_guard.py"
    head_gate = head / "tools" / "ci" / "md_guard.py"
    if base_gate.is_file() and not head_gate.is_file():
        findings.append(
            Finding(
                rule="md-guard-removed",
                detail="删除了 tools/ci/md_guard.py",
            )
        )
    base_check, _base_error = _try_read_text(base / "tools" / "ci" / "check.py")
    head_check, _head_error = _try_read_text(head / "tools" / "ci" / "check.py")
    if (
        base_check is not None
        and "tools.ci.md_guard" in base_check
        and (head_check is None or "tools.ci.md_guard" not in head_check)
    ):
        findings.append(
            Finding(
                rule="md-guard-unwired",
                detail="tools/ci/check.py 不再调用 tools.ci.md_guard",
            )
        )
    return findings


def _check_import_guard_gate(base: Path, head: Path) -> list[Finding]:
    findings: list[Finding] = []
    base_gate = base / "tools" / "ci" / "import_guard.py"
    head_gate = head / "tools" / "ci" / "import_guard.py"
    if base_gate.is_file() and not head_gate.is_file():
        findings.append(
            Finding(
                rule="import-guard-removed",
                detail="删除了 tools/ci/import_guard.py",
            )
        )
    base_check, _base_error = _try_read_text(base / "tools" / "ci" / "check.py")
    head_check, _head_error = _try_read_text(head / "tools" / "ci" / "check.py")
    if (
        base_check is not None
        and "tools.ci.import_guard" in base_check
        and (head_check is None or "tools.ci.import_guard" not in head_check)
    ):
        findings.append(
            Finding(
                rule="import-guard-unwired",
                detail="tools/ci/check.py 不再调用 tools.ci.import_guard",
            )
        )
    return findings
