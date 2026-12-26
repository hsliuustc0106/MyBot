from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from tools.ci.repo_guard import main
from tools.ci.weaken import collect_test_node_ids, compare_trees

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


def test_repo_guard_does_not_execute_malicious_head_conftest(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    _seed_cli_tree(base)
    _seed_cli_tree(head)
    marker = tmp_path / "conftest-executed"
    (head / "tools" / "ci" / "tests" / "conftest.py").write_text(
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text('executed', encoding='utf-8')\n"
        "raise RuntimeError('head conftest imported')\n",
        encoding="utf-8",
    )
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 0
    assert not marker.exists()
    node_ids, error = collect_test_node_ids(head)
    assert error is None
    assert "tools/ci/tests/test_ok.py::test_ok" in node_ids
    assert not marker.exists()


def test_repo_guard_cli_fails_when_test_deleted(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    _seed_cli_tree(base)
    _seed_cli_tree(head)
    (base / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        "def test_ok() -> None:\n    assert True\n\ndef test_keep() -> None:\n    assert True\n",
        encoding="utf-8",
    )
    (head / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        "def test_ok() -> None:\n    assert True\n",
        encoding="utf-8",
    )
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1
    report = compare_trees(base, head)
    details = " ".join(
        finding.detail for finding in report.findings if finding.rule == "collected-tests"
    )
    assert "test_keep" in details


def test_repo_guard_cli_fails_when_test_renamed(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    _seed_cli_tree(base)
    _seed_cli_tree(head)
    (head / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        "def test_renamed() -> None:\n    assert True\n",
        encoding="utf-8",
    )
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1
    report = compare_trees(base, head)
    details = " ".join(
        finding.detail for finding in report.findings if finding.rule == "collected-tests"
    )
    assert "test_ok" in details


def test_repo_guard_cli_fails_when_test_commented_out(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    _seed_cli_tree(base)
    _seed_cli_tree(head)
    (base / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        "def test_ok() -> None:\n    assert True\n\ndef test_keep() -> None:\n    assert True\n",
        encoding="utf-8",
    )
    (head / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        "def test_ok() -> None:\n    assert True\n\n"
        "# def test_keep() -> None:\n"
        "#     assert True\n",
        encoding="utf-8",
    )
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1


def test_repo_guard_cli_fails_when_skip_marker_added(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    _seed_cli_tree(base)
    _seed_cli_tree(head)
    (head / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        "import pytest\n\n"
        "@pytest.mark.skip(reason='later')\n"
        "def test_ok() -> None:\n"
        "    assert True\n",
        encoding="utf-8",
    )
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1
    report = compare_trees(base, head)
    assert any(finding.rule == "skip-markers" for finding in report.findings)


def test_static_collector_finds_async_class_and_unittest_nodes(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _seed_cli_tree(root)
    (root / "tools" / "ci" / "tests" / "test_shapes.py").write_text(
        "import unittest\n\n"
        "async def test_async_case() -> None:\n"
        "    assert True\n\n"
        "class TestGroup:\n"
        "    def test_method(self) -> None:\n"
        "        assert True\n\n"
        "    async def test_async_method(self) -> None:\n"
        "        assert True\n\n"
        "class SampleTests(unittest.TestCase):\n"
        "    def test_unittest_method(self) -> None:\n"
        "        self.assertTrue(True)\n",
        encoding="utf-8",
    )
    node_ids, error = collect_test_node_ids(root)
    assert error is None
    assert "tools/ci/tests/test_shapes.py::test_async_case" in node_ids
    assert "tools/ci/tests/test_shapes.py::TestGroup::test_method" in node_ids
    assert "tools/ci/tests/test_shapes.py::TestGroup::test_async_method" in node_ids
    assert "tools/ci/tests/test_shapes.py::SampleTests::test_unittest_method" in node_ids


def test_repo_guard_cli_fails_when_async_or_class_tests_removed(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    _seed_cli_tree(base)
    _seed_cli_tree(head)
    rich = (
        "import unittest\n\n"
        "async def test_async_case() -> None:\n"
        "    assert True\n\n"
        "class TestGroup:\n"
        "    def test_method(self) -> None:\n"
        "        assert True\n\n"
        "class SampleTests(unittest.TestCase):\n"
        "    def test_unittest_method(self) -> None:\n"
        "        self.assertTrue(True)\n"
    )
    (base / "tools" / "ci" / "tests" / "test_shapes.py").write_text(rich, encoding="utf-8")
    (head / "tools" / "ci" / "tests" / "test_shapes.py").write_text(
        "def test_placeholder() -> None:\n    assert True\n",
        encoding="utf-8",
    )
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1
    report = compare_trees(base, head)
    details = " ".join(
        finding.detail for finding in report.findings if finding.rule == "collected-tests"
    )
    assert "test_async_case" in details
    assert "TestGroup::test_method" in details
    assert "SampleTests::test_unittest_method" in details


def test_static_collector_fails_closed_on_syntax_error(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    _seed_cli_tree(base)
    _seed_cli_tree(head)
    (head / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        "def test_ok(\n",
        encoding="utf-8",
    )
    node_ids, error = collect_test_node_ids(head)
    assert node_ids == frozenset()
    assert error is not None
    assert "无法解析" in error
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1
    report = compare_trees(base, head)
    assert any(finding.rule == "collected-tests" for finding in report.findings)


def test_static_collector_fails_closed_on_non_utf8(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _seed_cli_tree(root)
    (root / "tools" / "ci" / "tests" / "test_ok.py").write_bytes(b"\xff\xfe def test_ok():\n")
    node_ids, error = collect_test_node_ids(root)
    assert node_ids == frozenset()
    assert error is not None
    assert "UTF-8" in error


def test_static_collector_fails_closed_on_escaping_symlink(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    outside = tmp_path / "outside"
    outside.mkdir()
    _seed_cli_tree(root)
    secret = outside / "test_secret.py"
    secret.write_text("def test_secret() -> None:\n    assert True\n", encoding="utf-8")
    link = root / "tools" / "ci" / "tests" / "test_escape.py"
    link.symlink_to(secret)
    node_ids, error = collect_test_node_ids(root)
    assert node_ids == frozenset()
    assert error is not None
    assert "符号链接" in error


def _pair_cli_trees(tmp_path: Path) -> tuple[Path, Path]:
    base = tmp_path / "base"
    head = tmp_path / "head"
    _seed_cli_tree(base)
    _seed_cli_tree(head)
    return base, head


def test_repo_guard_fails_when_test_moved_into_if_false(tmp_path: Path) -> None:
    base, head = _pair_cli_trees(tmp_path)
    (head / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        "if False:\n    def test_ok() -> None:\n        assert True\n",
        encoding="utf-8",
    )
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1
    report = compare_trees(base, head)
    assert any(finding.rule == "collected-tests" for finding in report.findings)


def test_repo_guard_fails_when_test_moved_into_try_or_with(tmp_path: Path) -> None:
    base, head = _pair_cli_trees(tmp_path)
    (head / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        "try:\n    def test_ok() -> None:\n        assert True\nexcept Exception:\n    pass\n",
        encoding="utf-8",
    )
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1
    (head / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        "from contextlib import nullcontext\n"
        "with nullcontext():\n"
        "    def test_ok() -> None:\n"
        "        assert True\n",
        encoding="utf-8",
    )
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1


def test_repo_guard_fails_when_dunder_test_disabled(tmp_path: Path) -> None:
    base, head = _pair_cli_trees(tmp_path)
    (base / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        "def test_ok() -> None:\n    assert True\n\n"
        "class TestGroup:\n"
        "    def test_method(self) -> None:\n"
        "        assert True\n",
        encoding="utf-8",
    )
    (head / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        "__test__ = False\n\ndef test_ok() -> None:\n    assert True\n\n"
        "class TestGroup:\n"
        "    def test_method(self) -> None:\n"
        "        assert True\n",
        encoding="utf-8",
    )
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1

    (head / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        "def test_ok() -> None:\n    assert True\n\n"
        "class TestGroup:\n"
        "    __test__ = False\n"
        "    def test_method(self) -> None:\n"
        "        assert True\n",
        encoding="utf-8",
    )
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1

    (head / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        "def test_ok() -> None:\n    assert True\n\n"
        "test_ok.__test__ = False\n\n"
        "class TestGroup:\n"
        "    def test_method(self) -> None:\n"
        "        assert True\n",
        encoding="utf-8",
    )
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1


def test_repo_guard_fails_when_test_deleted_or_rebound(tmp_path: Path) -> None:
    base, head = _pair_cli_trees(tmp_path)
    source = (
        "def test_ok() -> None:\n    assert True\n\n"
        "def test_keep() -> None:\n    assert True\n\n"
        "class TestGroup:\n"
        "    def test_method(self) -> None:\n"
        "        assert True\n"
    )
    (base / "tools" / "ci" / "tests" / "test_ok.py").write_text(source, encoding="utf-8")
    (head / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        source + "\ndel test_keep\n",
        encoding="utf-8",
    )
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1

    (head / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        source + "\ntest_keep = None\n",
        encoding="utf-8",
    )
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1

    (head / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        source + "\ndel TestGroup\n",
        encoding="utf-8",
    )
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1


def test_repo_guard_fails_when_parametrize_cases_are_emptied(tmp_path: Path) -> None:
    base, head = _pair_cli_trees(tmp_path)
    parametrized = (
        "import pytest\n\n"
        "CASES = ('alpha', 'beta')\n\n"
        "@pytest.mark.parametrize('name', CASES)\n"
        "def test_case(name: str) -> None:\n"
        "    assert name\n\n"
        "@pytest.mark.parametrize('value', ['one', 'two'])\n"
        "def test_literal(value: str) -> None:\n"
        "    assert value\n"
    )
    (base / "tools" / "ci" / "tests" / "test_ok.py").write_text(parametrized, encoding="utf-8")
    (head / "tools" / "ci" / "tests" / "test_ok.py").write_text(parametrized, encoding="utf-8")
    node_ids, error = collect_test_node_ids(base)
    assert error is None
    assert "tools/ci/tests/test_ok.py::test_case[alpha]" in node_ids
    assert "tools/ci/tests/test_ok.py::test_literal[two]" in node_ids

    (head / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        parametrized.replace("CASES = ('alpha', 'beta')", "CASES = ()"),
        encoding="utf-8",
    )
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1
    report = compare_trees(base, head)
    details = " ".join(
        finding.detail for finding in report.findings if finding.rule == "collected-tests"
    )
    assert "test_case[alpha]" in details

    (head / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        parametrized.replace("['one', 'two']", "['one']"),
        encoding="utf-8",
    )
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1
    report = compare_trees(base, head)
    details = " ".join(
        finding.detail for finding in report.findings if finding.rule == "collected-tests"
    )
    assert "test_literal[two]" in details


def test_static_collector_fails_closed_on_directory_symlink_cycle(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _seed_cli_tree(root)
    loop = root / "tools" / "ci" / "tests" / "loop"
    loop.symlink_to(root / "tools" / "ci" / "tests")
    node_ids, error = collect_test_node_ids(root)
    assert node_ids == frozenset()
    assert error is not None
    assert "符号链接" in error or "循环" in error


def test_repo_guard_collects_indirect_unittest_subclass(tmp_path: Path) -> None:
    base, head = _pair_cli_trees(tmp_path)
    source = (
        "import unittest\n\n"
        "class Base(unittest.TestCase):\n"
        "    def test_base(self) -> None:\n"
        "        self.assertTrue(True)\n\n"
        "class Child(Base):\n"
        "    def test_sub(self) -> None:\n"
        "        self.assertTrue(True)\n"
    )
    (base / "tools" / "ci" / "tests" / "test_ok.py").write_text(source, encoding="utf-8")
    (head / "tools" / "ci" / "tests" / "test_ok.py").write_text(source, encoding="utf-8")
    node_ids, error = collect_test_node_ids(base)
    assert error is None
    assert "tools/ci/tests/test_ok.py::Child::test_sub" in node_ids
    (head / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        "import unittest\n\n"
        "class Base(unittest.TestCase):\n"
        "    def test_base(self) -> None:\n"
        "        self.assertTrue(True)\n\n"
        "class Child(Base):\n"
        "    pass\n",
        encoding="utf-8",
    )
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1
    report = compare_trees(base, head)
    details = " ".join(
        finding.detail for finding in report.findings if finding.rule == "collected-tests"
    )
    assert "Child::test_sub" in details


def test_static_collector_keeps_unittest_subclass_with_init(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _seed_cli_tree(root)
    (root / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        "import unittest\n\n"
        "class SampleTests(unittest.TestCase):\n"
        "    def __init__(self, methodName: str = 'runTest') -> None:\n"
        "        super().__init__(methodName)\n\n"
        "    def test_kept(self) -> None:\n"
        "        self.assertTrue(True)\n\n"
        "class TestPlain:\n"
        "    def __init__(self) -> None:\n"
        "        pass\n\n"
        "    def test_hidden(self) -> None:\n"
        "        assert True\n",
        encoding="utf-8",
    )
    node_ids, error = collect_test_node_ids(root)
    assert error is None
    assert "tools/ci/tests/test_ok.py::SampleTests::test_kept" in node_ids
    assert "tools/ci/tests/test_ok.py::TestPlain::test_hidden" not in node_ids


def test_static_collector_fails_closed_on_corrupt_pyproject(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _seed_cli_tree(root)
    (root / "pyproject.toml").write_text("this is not valid toml [[[\n", encoding="utf-8")
    node_ids, error = collect_test_node_ids(root)
    assert node_ids == frozenset()
    assert error is not None
    assert "pyproject.toml" in error
    assert "无法解析" in error


def test_repo_guard_fails_when_test_becomes_fixture(tmp_path: Path) -> None:
    base, head = _pair_cli_trees(tmp_path)
    (head / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        "import pytest\n\n@pytest.fixture\ndef test_ok() -> None:\n    assert True\n",
        encoding="utf-8",
    )
    node_ids, error = collect_test_node_ids(head)
    assert error is None
    assert "tools/ci/tests/test_ok.py::test_ok" not in node_ids
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1
    report = compare_trees(base, head)
    assert any(finding.rule == "collected-tests" for finding in report.findings)

    (head / "tools" / "ci" / "tests" / "test_ok.py").write_text(
        "import pytest\n\n@pytest.fixture(name='ok')\ndef test_ok() -> None:\n    assert True\n",
        encoding="utf-8",
    )
    assert main(["--base", str(base), "--head", str(head), "--skip-pytest"]) == 1


def test_weaken_collector_source_does_not_invoke_pytest() -> None:
    source = (ROOT / "tools" / "ci" / "weaken.py").read_text(encoding="utf-8")
    collector = source.split("def collect_test_node_ids", 1)[1].split(
        "def collect_skip_markers", 1
    )[0]
    assert "--collect-only" not in source
    assert "subprocess" not in collector
    assert "sys.executable" not in collector


def test_repo_guard_pytest_runs_only_structural_gate_tests(tmp_path: Path) -> None:
    base, head = _pair_cli_trees(tmp_path)
    for root in (base, head):
        (root / "tools" / "archgate" / "tests").mkdir(parents=True)
        (root / "tools" / "archgate" / "tests" / "test_gate.py").write_text(
            "def test_gate() -> None:\n    assert True\n",
            encoding="utf-8",
        )
        (root / "components" / "demo" / "tests").mkdir(parents=True)
        (root / "components" / "demo" / "tests" / "test_boom.py").write_text(
            "def test_boom() -> None:\n    raise AssertionError('components tests must not run')\n",
            encoding="utf-8",
        )
        (root / "pyproject.toml").write_text(
            "[tool.pytest.ini_options]\n"
            'testpaths = ["tools/ci/tests", "tools/archgate/tests", "components"]\n'
            '[tool.pyright]\ntypeCheckingMode = "strict"\n'
            '[tool.ruff.lint]\nselect = ["E"]\n',
            encoding="utf-8",
        )
    assert main(["--base", str(base), "--head", str(head)]) == 0


def test_repo_guard_cli_accepts_git_ref_for_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    _seed_cli_tree(repo)
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True, text=True)
    subprocess.run(
        ["git", "config", "user.email", "repo-guard@example.test"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "repo-guard"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True, text=True)
    subprocess.run(
        ["git", "commit", "-m", "seed"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    head = tmp_path / "head"
    shutil.copytree(repo, head, ignore=shutil.ignore_patterns(".git"))
    monkeypatch.chdir(repo)
    assert main(["--base", "HEAD", "--head", str(head), "--skip-pytest"]) == 0
