"""AG-06: committed files must stay within size limits and hygiene rules."""

from __future__ import annotations

from pathlib import Path

from tools.archgate.discover import iter_fixture_files
from tools.archgate.models import RepoContext, Violation
from tools.archgate.paths import CONTRACT_GENERATED_PREFIX, MAX_FILE_BYTES, posix_relative

_FORBIDDEN_DIR_NAMES = frozenset(
    {
        "DSH_HOME",
        ".dsh",
        "dsh-home",
        "logs",
        "log",
        "node_modules",
        "__pycache__",
        "dist",
        "build",
    }
)
_FORBIDDEN_DIR_NAMES_LOWER = frozenset(name.lower() for name in _FORBIDDEN_DIR_NAMES)
_FORBIDDEN_SUFFIXES = frozenset({".log", ".pyc", ".pyo"})


def check_ag06(context: RepoContext) -> list[Violation]:
    violations: list[Violation] = []
    seen_dirs: set[str] = set()
    for path in _ag06_files(context):
        relative = posix_relative(context.root, path)
        violations.extend(_check_forbidden_path(relative, seen_dirs))
        try:
            size = path.stat().st_size
        except OSError as exc:
            violations.append(
                Violation(
                    rule_id="AG-06",
                    path=relative,
                    message=f"无法读取文件大小: {exc}",
                )
            )
            continue
        if size > MAX_FILE_BYTES:
            violations.append(
                Violation(
                    rule_id="AG-06",
                    path=relative,
                    message=f"文件大小 {size} 字节，超过上限 {MAX_FILE_BYTES} 字节",
                )
            )
        if _is_generated_artifact(path, relative):
            violations.append(
                Violation(
                    rule_id="AG-06",
                    path=relative,
                    message="禁止提交生成物、DSH 运行时、DSH_HOME 或日志",
                )
            )
    return violations


def _ag06_files(context: RepoContext) -> tuple[Path, ...]:
    files = list(context.files)
    if context.skip_fixture_tree:
        files.extend(iter_fixture_files(context.root))
    return tuple(files)


def _check_forbidden_path(relative: str, seen_dirs: set[str]) -> list[Violation]:
    violations: list[Violation] = []
    parts = Path(relative).parts
    accumulated: list[str] = []
    for part in parts[:-1]:
        accumulated.append(part)
        current = "/".join(accumulated)
        if part.lower() in _FORBIDDEN_DIR_NAMES_LOWER and current not in seen_dirs:
            seen_dirs.add(current)
            violations.append(
                Violation(
                    rule_id="AG-06",
                    path=current,
                    message="禁止提交生成物、DSH 运行时、DSH_HOME 或日志",
                )
            )
    return violations


def _is_generated_artifact(path: Path, relative: str) -> bool:
    if relative == "contracts/generated" or relative.startswith(CONTRACT_GENERATED_PREFIX):
        return False
    name = path.name
    if path.suffix.lower() in _FORBIDDEN_SUFFIXES:
        return True
    return ".log." in name.lower()
