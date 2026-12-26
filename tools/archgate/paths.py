"""Path helpers for repository and fixture scans."""

from __future__ import annotations

from pathlib import Path

FIXTURE_RELATIVE = Path("tools/archgate/fixtures")
REPO_TEST_ROOTS: tuple[str, ...] = (
    "tools/ci/tests",
    "tools/archgate/tests",
    "testing",
)
CONTRACT_GENERATED_PREFIX = "contracts/generated/"
SKIP_DIR_NAMES: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        ".ruff_cache",
        ".pytest_cache",
        ".mypy_cache",
        ".pyright",
        ".uv",
        ".cache",
        "htmlcov",
        "__pycache__",
    }
)
MAX_FILE_BYTES = 1_048_576


def posix_relative(root: Path, path: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def is_under(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
    except ValueError:
        return False
    return True


def fixture_tree(root: Path) -> Path:
    return (root / FIXTURE_RELATIVE).resolve()


def should_skip_dir(root: Path, directory: Path, *, skip_fixture_tree: bool) -> bool:
    if directory.name in SKIP_DIR_NAMES:
        return True
    return bool(skip_fixture_tree and directory.resolve() == fixture_tree(root))
