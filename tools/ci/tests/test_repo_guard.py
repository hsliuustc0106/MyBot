from __future__ import annotations

import os
from pathlib import Path

from tools.ci.repo_guard import main

_DEFAULT_ROOT = Path(__file__).resolve().parents[3]
_ENV_ROOT = os.environ.get("MYBOT_REPO_ROOT")
ROOT = Path(_ENV_ROOT).resolve() if _ENV_ROOT else _DEFAULT_ROOT
WORKFLOW = ROOT / ".github" / "workflows" / "repo-guard.yml"


def test_repo_guard_cli_passes_on_identical_trees(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    for root in (base, head):
        (root / "tools" / "ci" / "tests").mkdir(parents=True)
        (root / "pyproject.toml").write_text(
            '[tool.pytest.ini_options]\ntestpaths = ["tools/ci/tests"]\n'
            '[tool.pyright]\ntypeCheckingMode = "strict"\n'
            '[tool.ruff.lint]\nselect = ["E"]\n',
            encoding="utf-8",
        )
        (root / "tools" / "ci" / "tests" / "test_ok.py").write_text(
            "def test_ok() -> None:\n    assert True\n",
            encoding="utf-8",
        )
        (root / "README.md").write_text("ok\n", encoding="utf-8")
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 0


_GUARD_WORKFLOW = """
name: repo-guard
on:
  pull_request_target:
    branches: [main]
    types: [opened, synchronize, reopened, ready_for_review]
permissions:
  contents: read
jobs:
  repo-guard:
    name: repo-guard
    runs-on: ubuntu-latest
    steps:
      - name: Fail closed on fork pull requests
        if: >-
          github.event.pull_request.head.repo == null
          || github.event.pull_request.head.repo.full_name != github.repository
        run: exit 1
      - name: Checkout trusted base
        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          ref: ${{ github.event.pull_request.base.ref }}
          path: trusted
          persist-credentials: false
      - name: Checkout pull request head
        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          ref: ${{ github.event.pull_request.head.sha }}
          path: pr
          persist-credentials: false
      - name: Install uv
        uses: astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951
        with:
          enable-cache: false
      - name: Run trusted repo-guard
        working-directory: trusted
        run: uv run python -m tools.ci.repo_guard --base . --head ../pr
""".lstrip()

_PR_WORKFLOW = """
name: pr
on:
  pull_request:
jobs:
  python-checks:
    name: ruff, pyright, pytest
    runs-on: ubuntu-latest
    steps:
      - run: uv run pytest
""".lstrip()


def _seed_cli_tree(root: Path) -> None:
    (root / "tools" / "ci" / "tests").mkdir(parents=True)
    (root / ".github" / "workflows").mkdir(parents=True)
    (root / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\ntestpaths = ["tools/ci/tests"]\n'
        '[tool.pyright]\ntypeCheckingMode = "strict"\n'
        '[tool.ruff.lint]\nselect = ["E"]\n',
        encoding="utf-8",
    )
    (root / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        "def test_ok() -> None:\n    assert True\n",
        encoding="utf-8",
    )
    (root / "tools" / "ci" / "weaken.py").write_text("VALUE = 1\n", encoding="utf-8")
    (root / ".github" / "workflows" / "repo-guard.yml").write_text(
        _GUARD_WORKFLOW, encoding="utf-8"
    )
    (root / ".github" / "workflows" / "pr.yml").write_text(_PR_WORKFLOW, encoding="utf-8")


def test_repo_guard_cli_fails_on_ruff_lint_exclude(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    _seed_cli_tree(base)
    _seed_cli_tree(head)
    (head / "ruff.toml").write_text('[lint]\nselect = ["E"]\nexclude = ["*"]\n', encoding="utf-8")
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1


def test_repo_guard_cli_passes_when_pyright_text_is_in_docstring(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    _seed_cli_tree(base)
    _seed_cli_tree(head)
    marker = "# pyright: " + "reportAssignmentType=false"
    (head / "tools" / "ci" / "weaken.py").write_text(
        'def _doc() -> None:\n    """\n    ' + marker + '\n    """\n    return None\n',
        encoding="utf-8",
    )
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 0


def test_repo_guard_cli_fails_on_real_pyright_comment(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    _seed_cli_tree(base)
    _seed_cli_tree(head)
    marker = "# pyright: " + "reportAssignmentType=false"
    (head / "tools" / "ci" / "weaken.py").write_text(marker + "\nVALUE = 1\n", encoding="utf-8")
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1


def test_repo_guard_cli_fails_when_pyright_weakened(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    for root in (base, head):
        (root / "tools" / "ci" / "tests").mkdir(parents=True)
        (root / "pyproject.toml").write_text(
            '[tool.pytest.ini_options]\ntestpaths = ["tools/ci/tests"]\n'
            '[tool.pyright]\ntypeCheckingMode = "strict"\n'
            '[tool.ruff.lint]\nselect = ["E"]\n',
            encoding="utf-8",
        )
        (root / "tools" / "ci" / "tests" / "test_ok.py").write_text(
            "def test_ok() -> None:\n    assert True\n",
            encoding="utf-8",
        )
    (head / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\ntestpaths = ["tools/ci/tests"]\n'
        '[tool.pyright]\ntypeCheckingMode = "basic"\n'
        '[tool.ruff.lint]\nselect = ["E"]\n',
        encoding="utf-8",
    )
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1


def test_workflow_uses_pull_request_target_and_read_only_permissions() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "pull_request_target:" in text
    assert "branches: [main]" in text
    assert "opened, synchronize, reopened, ready_for_review" in text
    assert "contents: read" in text
    assert "contents: write" not in text
    assert "pull-requests: write" not in text
    assert "secrets." not in text
    assert "enable-cache: false" in text
    assert "actions/cache" not in text
    assert "persist-credentials: false" in text
    assert "persist-credentials: true" not in text
    assert "timeout-minutes:" in text
    assert "github.event.pull_request.number" in text
    assert "path: trusted" in text
    assert "path: pr" in text
    assert "python -m tools.ci.repo_guard --base . --head ../pr" in text
    assert "working-directory: trusted" in text
    assert "working-directory: pr" not in text
    assert "github.event.pull_request.base.ref" in text
    assert "github.event.pull_request.base.sha" not in text
    assert "secrets[" not in text
    assert "toJSON(secrets)" not in text


def test_workflow_fails_closed_on_forks() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "head.repo.full_name != github.repository" in text
    assert "Fail closed on fork pull requests" in text


def test_workflow_does_not_contain_assembled_fake_tokens() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    fake_pat = "ghp_" + ("A" * 36)
    fake_github = "github_pat_" + ("B" * 22)
    assert fake_pat not in text
    assert fake_github not in text
