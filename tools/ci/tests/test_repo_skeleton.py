import os
from pathlib import Path

_DEFAULT_ROOT = Path(__file__).resolve().parents[3]
_ENV_ROOT = os.environ.get("MYBOT_REPO_ROOT")
ROOT = Path(_ENV_ROOT).resolve() if _ENV_ROOT else _DEFAULT_ROOT

REQUIRED_FILES: tuple[str, ...] = (
    "README.md",
    "AGENTS.md",
    "CONTRIBUTING.md",
    "NOTICE",
    "LICENSE",
    ".gitignore",
    ".editorconfig",
    ".node-version",
    "pyproject.toml",
    "uv.lock",
    ".github/workflows/pr.yml",
    ".github/workflows/repo-guard.yml",
    "docs/protocols/README.md",
    "docs/protocols/working-rules.md",
    "docs/protocols/testing.md",
    "docs/protocols/persistence-and-harness.md",
    "docs/protocols/archgate.md",
    "docs/adr/template.md",
    "docs/adr/0001-monorepo-component-boundaries.md",
    "docs/adr/0002-dsh-acp-pinned-patches.md",
    "docs/adr/0003-control-store-authority.md",
    "docs/adr/0004-draft-final-stop-visibility.md",
    "docs/adr/0005-macos-local-web-ui.md",
    "docs/adr/0006-pyright-strict.md",
    "docs/adr/0007-automated-merge-policy.md",
    "docs/adr/README.md",
    "docs/features/_template/README.md",
    "docs/features/_template/feature.md",
    "tools/ci/__init__.py",
    "tools/ci/weaken.py",
    "tools/ci/yaml_load.py",
    "tools/ci/repo_guard.py",
    "tools/ci/tests/test_repo_skeleton.py",
    "tools/ci/tests/test_weaken.py",
    "tools/ci/tests/test_repo_guard.py",
)

FORBIDDEN_PREFIXES: tuple[str, ...] = (
    "components/",
    "contracts/",
    "tools/archgate/",
    "testing/catalog/",
)


def test_required_files_exist() -> None:
    missing = [name for name in REQUIRED_FILES if not (ROOT / name).is_file()]
    assert missing == []


def test_later_slice_trees_are_absent() -> None:
    present = [
        prefix
        for prefix in FORBIDDEN_PREFIXES
        if (ROOT / prefix.rstrip("/")).exists()
    ]
    assert present == []


def test_agents_md_is_at_most_one_page() -> None:
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    line_count = len(text.splitlines())
    assert line_count <= 60


def test_node_version_meets_dsh_engines() -> None:
    version = (ROOT / ".node-version").read_text(encoding="utf-8").strip()
    parts = tuple(int(part) for part in version.split("."))
    assert parts >= (24, 22, 3)


def test_gitignore_covers_secrets_dsh_home_and_logs() -> None:
    text = (ROOT / ".gitignore").read_text(encoding="utf-8")
    for needle in (".env", "DSH_HOME/", "*.log", "logs/"):
        assert needle in text
