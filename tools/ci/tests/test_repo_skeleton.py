import os
import shutil
import subprocess
import sys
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
    "tools/archgate/__init__.py",
    "tools/archgate/__main__.py",
    "tools/archgate/cli.py",
    "tools/archgate/engine.py",
    "tools/archgate/schemas/component.schema.json",
    "tools/ci/registry.py",
    "tools/ci/lane.py",
    "tools/ci/tests/test_registry.py",
    "tools/ci/tests/test_lane.py",
    "testing/catalog/cases.yaml",
    "testing/catalog/cases.schema.json",
)

FORBIDDEN_PREFIXES: tuple[str, ...] = (
    "components/",
    "contracts/",
)


def test_required_files_exist() -> None:
    missing = [name for name in REQUIRED_FILES if not (ROOT / name).is_file()]
    assert missing == []


def test_later_slice_trees_are_absent() -> None:
    # Slice-local invariant for the tree that owns this test file.
    # repo-guard sets MYBOT_REPO_ROOT to the PR tree; later slices may add
    # components/, so this check must not run against ROOT.
    present = [
        prefix for prefix in FORBIDDEN_PREFIXES if (_DEFAULT_ROOT / prefix.rstrip("/")).exists()
    ]
    assert present == []


def test_repo_guard_skeleton_allows_later_slice_dirs_on_pr_tree(tmp_path: Path) -> None:
    if _ENV_ROOT:
        return
    pr_tree = tmp_path / "pr"
    for relative in REQUIRED_FILES:
        source = _DEFAULT_ROOT / relative
        target = pr_tree / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    archgate = pr_tree / "tools" / "archgate" / "placeholder.txt"
    component = pr_tree / "components" / "demo" / "placeholder.txt"
    archgate.parent.mkdir(parents=True, exist_ok=True)
    component.parent.mkdir(parents=True, exist_ok=True)
    archgate.write_text("ok\n", encoding="utf-8")
    component.write_text("ok\n", encoding="utf-8")
    env = os.environ.copy()
    env["MYBOT_REPO_ROOT"] = str(pr_tree)
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "tools/ci/tests/test_repo_skeleton.py",
            "-q",
            "--override-ini",
            "addopts=",
        ],
        cwd=_DEFAULT_ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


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
