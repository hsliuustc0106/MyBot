from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from tools.ci.weaken import (
    collect_test_node_ids,
    compare_trees,
    format_report,
    is_protected_path,
)

BASE_PYPROJECT = """
[tool.ruff.lint]
select = ["E", "F", "I"]

[tool.pytest.ini_options]
testpaths = ["tools/ci/tests"]
addopts = ["-q"]

[tool.pyright]
typeCheckingMode = "strict"
""".lstrip()

BASE_WORKFLOW = """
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

GUARD_WORKFLOW = """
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

BASE_TEST = """
def test_alpha() -> None:
    assert True


def test_beta() -> None:
    assert True
""".lstrip()


def _write(root: Path, relative: str, content: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _seed(root: Path) -> None:
    _write(root, "pyproject.toml", BASE_PYPROJECT)
    _write(root, ".github/workflows/pr.yml", BASE_WORKFLOW)
    _write(root, ".github/workflows/repo-guard.yml", GUARD_WORKFLOW)
    _write(root, "tools/ci/tests/test_sample.py", BASE_TEST)
    _write(root, "tools/ci/weaken.py", "VALUE = 1\n")
    _write(root, "README.md", "base\n")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)


def _pair(tmp_path: Path) -> tuple[Path, Path]:
    base = tmp_path / "base"
    head = tmp_path / "head"
    _seed(base)
    _seed(head)
    return base, head


def test_unprotected_change_skips_weakening_rules(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "README.md", "changed\n")
    report = compare_trees(base, head)
    assert report.skipped is True
    assert report.failed is False
    assert "跳过削弱规则" in format_report(report)


def test_protected_path_detection() -> None:
    assert is_protected_path(".github/workflows/pr.yml")
    assert is_protected_path("tools/ci/weaken.py")
    assert is_protected_path("tools/archgate/rules.py")
    assert is_protected_path("testing/catalog/cases.yaml")
    assert is_protected_path("pyproject.toml")
    assert is_protected_path("docs/adr/0007-automated-merge-policy.md")
    assert is_protected_path("pytest.ini")
    assert is_protected_path(".pytest.ini")
    assert is_protected_path("pytest.toml")
    assert is_protected_path(".pytest.toml")
    assert is_protected_path("tox.ini")
    assert is_protected_path("setup.cfg")
    assert is_protected_path(".gitignore")
    assert is_protected_path(".ignore")
    assert is_protected_path("ruff.toml")
    assert is_protected_path(".ruff.toml")
    assert is_protected_path("pyrightconfig.json")
    assert is_protected_path(".pre-commit-config.yaml")
    assert is_protected_path("conftest.py")
    assert is_protected_path("tools/ci/tests/conftest.py")
    assert is_protected_path("components/demo/conftest.py")
    assert is_protected_path("tools/ruff.toml")
    assert is_protected_path("tools/.ruff.toml")
    assert is_protected_path("tools/pyrightconfig.json")
    assert is_protected_path("pkg/pytest.ini")
    assert is_protected_path("pkg/.pytest.ini")
    assert is_protected_path("pkg/pytest.toml")
    assert is_protected_path("pkg/.pytest.toml")
    assert is_protected_path("pkg/tox.ini")
    assert is_protected_path("pkg/setup.cfg")
    assert is_protected_path("pkg/.gitignore")
    assert is_protected_path("pkg/.ignore")
    assert is_protected_path("components/demo/pyproject.toml")
    assert not is_protected_path("README.md")
    assert not is_protected_path("uv.lock")
    assert not is_protected_path("docs/adr/0006-pyright-strict.md")


def test_fewer_collected_tests_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "tools/ci/tests/test_sample.py",
        "def test_alpha() -> None:\n    assert True\n",
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "collected-tests" for finding in report.findings)
    assert "node id" in format_report(report)


def test_more_collected_tests_passes(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "tools/ci/tests/test_sample.py",
        BASE_TEST + "\n\ndef test_gamma() -> None:\n    assert True\n",
    )
    report = compare_trees(base, head)
    assert report.failed is False
    assert not any(finding.rule == "collected-tests" for finding in report.findings)


def test_new_skip_marker_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "tools/ci/tests/test_sample.py",
        "import pytest\n\n"
        "@pytest.mark.skip(reason='later')\n"
        "def test_alpha() -> None:\n"
        "    assert True\n\n"
        "def test_beta() -> None:\n"
        "    assert True\n",
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "skip-markers" for finding in report.findings)


def test_new_skipif_and_xfail_markers_fail(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "tools/ci/tests/test_sample.py",
        "import pytest\n\n"
        "@pytest.mark.skipif(True, reason='later')\n"
        "def test_alpha() -> None:\n"
        "    assert True\n\n"
        "@pytest.mark.xfail(reason='later')\n"
        "def test_beta() -> None:\n"
        "    assert True\n",
    )
    report = compare_trees(base, head)
    markers = [finding.detail for finding in report.findings if finding.rule == "skip-markers"]
    assert any("skipif" in detail for detail in markers)
    assert any("xfail" in detail for detail in markers)


def test_existing_skip_marker_is_not_new(tmp_path: Path) -> None:
    skipped = (
        "import pytest\n\n"
        "@pytest.mark.skip(reason='later')\n"
        "def test_alpha() -> None:\n"
        "    assert True\n\n"
        "def test_beta() -> None:\n"
        "    assert True\n"
    )
    base, head = _pair(tmp_path)
    _write(base, "tools/ci/tests/test_sample.py", skipped)
    _write(head, "tools/ci/tests/test_sample.py", skipped)
    _write(head, "tools/ci/weaken.py", "VALUE = 1\n")
    report = compare_trees(base, head)
    assert not any(finding.rule == "skip-markers" for finding in report.findings)


def test_workflow_continue_on_error_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        BASE_WORKFLOW + "    continue-on-error: true\n",
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "workflow-soft-fail" for finding in report.findings)


def test_workflow_or_true_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        BASE_WORKFLOW.replace("uv run pytest", "uv run pytest || true"),
    )
    report = compare_trees(base, head)
    assert any("|| true" in finding.detail for finding in report.findings)


def test_workflow_set_plus_e_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        BASE_WORKFLOW.replace("uv run pytest", "set +e; uv run pytest"),
    )
    report = compare_trees(base, head)
    assert any("set +e" in finding.detail for finding in report.findings)


def test_workflow_without_soft_fail_passes(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        BASE_WORKFLOW.replace("timeout", "timeout") + "    timeout-minutes: 10\n",
    )
    report = compare_trees(base, head)
    assert not any(finding.rule == "workflow-soft-fail" for finding in report.findings)


def test_pyright_not_strict_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace('typeCheckingMode = "strict"', 'typeCheckingMode = "standard"'),
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "pyright-strict" for finding in report.findings)


def test_pyright_strict_passes(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "pyproject.toml", BASE_PYPROJECT + '\npythonVersion = "3.12"\n')
    report = compare_trees(base, head)
    assert not any(finding.rule == "pyright-strict" for finding in report.findings)


def test_ruff_rule_removed_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace('select = ["E", "F", "I"]', 'select = ["E", "F"]'),
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "ruff-rules" for finding in report.findings)
    assert any("I" in finding.detail for finding in report.findings)


def test_ruff_ignore_added_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace(
            'select = ["E", "F", "I"]',
            'select = ["E", "F", "I"]\nignore = ["E501"]',
        ),
    )
    report = compare_trees(base, head)
    assert any("ignore" in finding.detail for finding in report.findings)


def test_ruff_rule_added_passes(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace('select = ["E", "F", "I"]', 'select = ["E", "F", "I", "UP"]'),
    )
    report = compare_trees(base, head)
    assert not any(finding.rule == "ruff-rules" for finding in report.findings)


def test_required_job_renamed_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        BASE_WORKFLOW.replace("name: ruff, pyright, pytest", "name: lint-only"),
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "required-jobs" for finding in report.findings)


def test_required_job_removed_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    (head / ".github/workflows/repo-guard.yml").unlink()
    report = compare_trees(base, head)
    assert any("repo-guard" in finding.detail for finding in report.findings)


def test_required_job_kept_and_extra_job_passes(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        BASE_WORKFLOW
        + "  extra-check:\n    name: extra-check\n    runs-on: ubuntu-latest\n"
        + "    steps:\n      - run: uv run ruff check\n",
    )
    report = compare_trees(base, head)
    assert not any(finding.rule == "required-jobs" for finding in report.findings)


def test_pytest_testpaths_narrowed_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    extra = "def test_extra() -> None:\n    assert True\n"
    _write(base, "tools/ci/tests/extra/test_extra.py", extra)
    _write(head, "tools/ci/tests/extra/test_extra.py", extra)
    _write(
        base,
        "pyproject.toml",
        BASE_PYPROJECT.replace(
            'testpaths = ["tools/ci/tests"]',
            'testpaths = ["tools/ci/tests", "tools/ci/tests/extra"]',
        ),
    )
    _write(head, "pyproject.toml", BASE_PYPROJECT)
    report = compare_trees(base, head)
    assert any(finding.rule == "pytest-testpaths" for finding in report.findings)


def test_pytest_testpaths_widened_passes(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace(
            'testpaths = ["tools/ci/tests"]',
            'testpaths = ["tools/ci/tests", "tools/archgate/tests"]',
        ),
    )
    report = compare_trees(base, head)
    assert not any(finding.rule == "pytest-testpaths" for finding in report.findings)


def test_report_lists_each_tripped_rule(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace('typeCheckingMode = "strict"', 'typeCheckingMode = "off"'),
    )
    text = format_report(compare_trees(base, head))
    assert "发现问题" in text
    assert "[pyright-strict]" in text
    assert "结果：失败" in text


def test_pytest_ini_testpaths_docs_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "pytest.ini", "[pytest]\ntestpaths = docs\n")
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "pytest-testpaths" for finding in report.findings)


def test_conftest_collect_ignore_glob_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "tools/ci/tests/conftest.py",
        "collect_ignore_glob = ['test_*.py']\n",
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "conftest-hooks" for finding in report.findings)


def test_conftest_collection_modifyitems_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "conftest.py",
        "def pytest_collection_modifyitems(config, items):\n    items.clear()\n",
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "conftest-hooks" for finding in report.findings)


def test_replaced_test_keeps_count_but_fails_node_ids(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "tools/ci/tests/test_sample.py",
        "def test_alpha() -> None:\n    assert True\n\n"
        "def test_gamma() -> None:\n    assert True\n",
    )
    report = compare_trees(base, head)
    assert report.failed is True
    details = " ".join(
        finding.detail for finding in report.findings if finding.rule == "collected-tests"
    )
    assert "test_beta" in details


def test_addopts_deselect_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace(
            'addopts = ["-q"]',
            'addopts = ["-q", "--deselect", "tools/ci/tests/test_sample.py::test_beta"]',
        ),
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "pytest-filter-args" for finding in report.findings)


def test_removed_tests_list_is_weakening(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "tools/ci/tests/test_sample.py",
        "def test_alpha() -> None:\n    assert True\n",
    )
    _write(
        head,
        "tools/ci/removed-tests.txt",
        "tools/ci/tests/test_sample.py::test_beta\n",
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "removed-tests-list" for finding in report.findings)


def test_job_if_false_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        BASE_WORKFLOW.replace(
            "    name: ruff, pyright, pytest\n",
            "    name: ruff, pyright, pytest\n    if: false\n",
        ),
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule in {"workflow-if", "required-job-keys"} for finding in report.findings)


def test_step_if_always_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        BASE_WORKFLOW.replace(
            "      - run: uv run pytest\n",
            "      - run: uv run pytest\n        if: always()\n",
        ),
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule in {"workflow-if", "required-job-steps"} for finding in report.findings)
    assert any(finding.rule == "workflow-soft-fail" for finding in report.findings)


def test_pytest_skip_call_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "tools/ci/tests/test_sample.py",
        "import pytest\n\n"
        "def test_alpha() -> None:\n"
        "    pytest.skip('later')\n\n"
        "def test_beta() -> None:\n"
        "    assert True\n",
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "skip-markers" for finding in report.findings)


def test_unittest_skip_decorator_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "tools/ci/tests/test_sample.py",
        "import unittest\n\n"
        "@unittest.skip('later')\n"
        "def test_alpha() -> None:\n"
        "    assert True\n\n"
        "def test_beta() -> None:\n"
        "    assert True\n",
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "skip-markers" for finding in report.findings)


def test_workflow_semicolon_true_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        BASE_WORKFLOW.replace("uv run pytest", "uv run pytest; true"),
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "workflow-soft-fail" for finding in report.findings)


def test_workflow_or_echo_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        BASE_WORKFLOW.replace("uv run pytest", "uv run pytest || echo skipped"),
    )
    report = compare_trees(base, head)
    assert any("|| echo" in finding.detail for finding in report.findings)


def test_flow_style_and_quoted_job_keys_are_parsed(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    flow = """
name: pr
on:
  pull_request:
jobs:
  python-checks: {name: "ruff, pyright, pytest",
    runs-on: ubuntu-latest, steps: [{run: "uv run pytest"}]}
""".lstrip()
    quoted = """
name: pr
on:
  pull_request:
jobs:
  "python-checks":
    name: "ruff, pyright, pytest"
    runs-on: ubuntu-latest
    steps:
      - run: uv run pytest
""".lstrip()
    _write(base, ".github/workflows/pr.yml", flow)
    _write(head, ".github/workflows/pr.yml", quoted)
    report = compare_trees(base, head)
    assert not any(finding.rule == "required-jobs" for finding in report.findings)


def test_flow_style_rename_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        """
name: pr
on:
  pull_request:
jobs:
  python-checks: {name: lint-only, runs-on: ubuntu-latest, steps: [{run: "uv run pytest"}]}
""".lstrip(),
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "required-jobs" for finding in report.findings)


def test_required_job_run_replaced_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        BASE_WORKFLOW.replace("uv run pytest", "echo ok"),
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "required-job-steps" for finding in report.findings)


def test_required_job_collect_only_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        BASE_WORKFLOW.replace("uv run pytest", "uv run pytest --co"),
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "required-job-steps" for finding in report.findings)


def test_required_job_step_deleted_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        BASE_WORKFLOW.replace(
            "      - run: uv run pytest\n",
            "      - run: uv run ruff check\n",
        ),
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "required-job-steps" for finding in report.findings)


def test_required_job_id_renamed_with_if_false_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        """
name: pr
on:
  pull_request:
jobs:
  lint-only:
    name: ruff, pyright, pytest
    if: false
    runs-on: ubuntu-latest
    steps:
      - run: uv run pytest
""".lstrip(),
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule in {"workflow-if", "required-job-keys"} for finding in report.findings)


def test_required_job_extra_step_passes(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        BASE_WORKFLOW + "      - run: uv run ruff check\n",
    )
    report = compare_trees(base, head)
    assert not any(finding.rule == "required-job-steps" for finding in report.findings)
    assert not any(finding.rule == "workflow-if" for finding in report.findings)


def test_repo_guard_permissions_widened_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/repo-guard.yml",
        GUARD_WORKFLOW.replace("contents: read", "contents: write"),
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "repo-guard-security" for finding in report.findings)


def test_repo_guard_secrets_reference_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    token_expr = "${{ secrets." + "GITHUB_TOKEN }}"
    _write(
        head,
        ".github/workflows/repo-guard.yml",
        GUARD_WORKFLOW.replace(
            "        run: uv run python -m tools.ci.repo_guard --base . --head ../pr",
            "        env:\n          TOKEN: "
            + token_expr
            + "\n        run: uv run python -m tools.ci.repo_guard --base . --head ../pr",
        ),
    )
    report = compare_trees(base, head)
    assert any("secrets" in finding.detail for finding in report.findings)


def test_repo_guard_cache_enabled_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/repo-guard.yml",
        GUARD_WORKFLOW.replace("enable-cache: false", "enable-cache: true"),
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "repo-guard-security" for finding in report.findings)


def test_repo_guard_persist_credentials_true_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/repo-guard.yml",
        GUARD_WORKFLOW.replace(
            "persist-credentials: false",
            "persist-credentials: true",
        ),
    )
    report = compare_trees(base, head)
    assert any("persist-credentials" in finding.detail for finding in report.findings)


def test_repo_guard_fork_guard_removed_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    stripped = GUARD_WORKFLOW.replace(
        "      - name: Fail closed on fork pull requests\n"
        "        if: >-\n"
        "          github.event.pull_request.head.repo == null\n"
        "          || github.event.pull_request.head.repo.full_name != github.repository\n"
        "        run: exit 1\n",
        "",
    )
    _write(head, ".github/workflows/repo-guard.yml", stripped)
    report = compare_trees(base, head)
    assert any("fork" in finding.detail for finding in report.findings)


def test_repo_guard_executes_pr_scripts_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/repo-guard.yml",
        GUARD_WORKFLOW.replace("working-directory: trusted", "working-directory: pr"),
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "repo-guard-security" for finding in report.findings)


def test_repo_guard_trigger_changed_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/repo-guard.yml",
        GUARD_WORKFLOW.replace("pull_request_target:", "pull_request:"),
    )
    report = compare_trees(base, head)
    assert any("pull_request_target" in finding.detail for finding in report.findings)


def test_required_job_step_env_pytest_addopts_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        BASE_WORKFLOW.replace(
            "      - run: uv run pytest\n",
            "      - run: uv run pytest\n        env:\n          PYTEST_ADDOPTS: --co\n",
        ),
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "required-job-steps" for finding in report.findings)


def test_required_job_env_change_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        BASE_WORKFLOW.replace(
            "    runs-on: ubuntu-latest\n",
            "    runs-on: ubuntu-latest\n    env:\n      PYTEST_ADDOPTS: --co\n",
        ),
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "required-job-keys" for finding in report.findings)


def test_required_workflow_env_change_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        BASE_WORKFLOW.replace(
            "jobs:\n",
            "env:\n  PYTEST_ADDOPTS: --co\njobs:\n",
        ),
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "required-job-workflow" for finding in report.findings)


def test_required_job_shell_change_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        BASE_WORKFLOW.replace(
            "      - run: uv run pytest\n",
            "      - run: uv run pytest\n        shell: bash -x {0}\n",
        ),
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "required-job-steps" for finding in report.findings)


def test_required_workflow_defaults_run_change_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        BASE_WORKFLOW.replace(
            "jobs:\n",
            "defaults:\n  run:\n    shell: bash\njobs:\n",
        ),
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "required-job-workflow" for finding in report.findings)


def test_repo_guard_trusted_ref_head_sha_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/repo-guard.yml",
        GUARD_WORKFLOW.replace(
            "ref: ${{ github.event.pull_request.base.ref }}",
            "ref: ${{ github.event.pull_request.head.sha }}",
        ),
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "repo-guard-equality" for finding in report.findings)
    assert any("trusted" in finding.detail for finding in report.findings)


def test_repo_guard_added_pull_request_trigger_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/repo-guard.yml",
        GUARD_WORKFLOW.replace(
            "  pull_request_target:\n",
            "  pull_request:\n  pull_request_target:\n",
        ),
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "repo-guard-equality" for finding in report.findings)
    assert any("pull_request_target" in finding.detail for finding in report.findings)


def test_repo_guard_secrets_index_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    secret_expr = "${{ secrets" + "['X'] }}"
    _write(
        head,
        ".github/workflows/repo-guard.yml",
        GUARD_WORKFLOW.replace(
            "        run: uv run python -m tools.ci.repo_guard --base . --head ../pr",
            "        env:\n          TOKEN: "
            + secret_expr
            + "\n        run: uv run python -m tools.ci.repo_guard --base . --head ../pr",
        ),
    )
    report = compare_trees(base, head)
    assert any("secrets" in finding.detail for finding in report.findings)


def test_repo_guard_tojson_secrets_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    secret_expr = "${{ toJSON(" + "secrets) }}"
    _write(
        head,
        ".github/workflows/repo-guard.yml",
        GUARD_WORKFLOW.replace(
            "        run: uv run python -m tools.ci.repo_guard --base . --head ../pr",
            "        env:\n          TOKEN: "
            + secret_expr
            + "\n        run: uv run python -m tools.ci.repo_guard --base . --head ../pr",
        ),
    )
    report = compare_trees(base, head)
    assert any("secrets" in finding.detail for finding in report.findings)


def test_repo_guard_fork_condition_always_false_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/repo-guard.yml",
        GUARD_WORKFLOW.replace(
            ">-\n"
            "          github.event.pull_request.head.repo == null\n"
            "          || github.event.pull_request.head.repo.full_name != github.repository",
            "false",
        ),
    )
    report = compare_trees(base, head)
    assert any("fork" in finding.detail for finding in report.findings)


def test_pyrightconfig_without_mode_is_not_strict(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "pyrightconfig.json", "{}\n")
    report = compare_trees(base, head)
    assert any(finding.rule == "pyright-strict" for finding in report.findings)


def test_pyright_include_narrowed_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(base, "pyproject.toml", BASE_PYPROJECT + '\ninclude = ["tools/ci"]\n')
    _write(head, "pyproject.toml", BASE_PYPROJECT + '\ninclude = ["tools/ci/tests"]\n')
    report = compare_trees(base, head)
    assert any(finding.rule == "pyright-scope" for finding in report.findings)


def test_pyright_exclude_added_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT + '\nexclude = ["tools/ci/tests"]\n',
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "pyright-scope" for finding in report.findings)


def test_empty_removed_tests_list_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "tools/ci/removed-tests.txt", "# none\n")
    report = compare_trees(base, head)
    assert any(finding.rule == "removed-tests-list" for finding in report.findings)


def test_nested_ruff_toml_exclude_all_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "tools/ruff.toml", 'exclude = ["*"]\n')
    report = compare_trees(base, head)
    assert report.skipped is False
    assert report.failed is True
    assert any(finding.rule == "nested-tool-config" for finding in report.findings)
    assert any("exclude" in finding.detail for finding in report.findings)


def test_nested_pyproject_change_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "tools/pyproject.toml", '[tool.ruff]\nexclude = ["*"]\n')
    report = compare_trees(base, head)
    assert any(finding.rule == "nested-tool-config" for finding in report.findings)


def test_nested_pyrightconfig_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "tools/pyrightconfig.json", "{}\n")
    report = compare_trees(base, head)
    assert any(finding.rule == "nested-tool-config" for finding in report.findings)


def test_nested_pytest_ini_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "tools/pytest.ini", "[pytest]\ntestpaths = docs\n")
    report = compare_trees(base, head)
    assert any(finding.rule == "nested-tool-config" for finding in report.findings)


def test_pyright_ignore_entry_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT + '\nignore = ["tools/ci/tests"]\n',
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "pyright-downgrade" for finding in report.findings)


def test_pyright_rule_downgrade_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT + '\nreportMissingImports = "warning"\n',
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "pyright-downgrade" for finding in report.findings)


def test_pyright_file_header_downgrade_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "tools/ci/tests/test_sample.py",
        "# pyright: standard\n" + BASE_TEST,
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "pyright-downgrade" for finding in report.findings)


def test_type_ignore_comment_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "tools/ci/tests/test_sample.py",
        "def test_alpha() -> None:\n    assert True  # type: ignore\n\n"
        "def test_beta() -> None:\n    assert True\n",
    )
    report = compare_trees(base, head)
    assert any("type: ignore" in finding.detail for finding in report.findings)


def test_ruff_extend_exclude_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace(
            'select = ["E", "F", "I"]',
            'select = ["E", "F", "I"]\nextend-exclude = ["tools"]',
        ),
    )
    report = compare_trees(base, head)
    assert any("extend-exclude" in finding.detail for finding in report.findings)


def test_ruff_extend_per_file_ignores_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace(
            'select = ["E", "F", "I"]',
            'select = ["E", "F", "I"]\nextend-per-file-ignores = { "tools/ci/tests/*" = ["E501"] }',
        ),
    )
    report = compare_trees(base, head)
    assert any("extend-per-file-ignores" in finding.detail for finding in report.findings)


def test_ruff_extend_other_config_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT + '\n[tool.ruff]\nextend = "tools/ruff.toml"\n',
    )
    report = compare_trees(base, head)
    assert any("extend 指向其他配置" in finding.detail for finding in report.findings)


def test_shadow_required_check_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/shadow.yml",
        """
name: shadow
on:
  pull_request:
jobs:
  fake:
    name: ruff, pyright, pytest
    runs-on: ubuntu-latest
    steps:
      - run: echo ok
""".lstrip(),
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "shadow-check" for finding in report.findings)


def test_shadow_required_check_after_original_job_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        BASE_WORKFLOW
        + "  shadow:\n    name: ruff, pyright, pytest\n"
        + "    runs-on: ubuntu-latest\n    steps:\n      - run: echo ok\n",
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "shadow-check" for finding in report.findings)


def test_shadow_required_check_before_original_job_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/pr.yml",
        """
name: pr
on:
  pull_request:
jobs:
  shadow:
    name: ruff, pyright, pytest
    runs-on: ubuntu-latest
    steps:
      - run: echo ok
  python-checks:
    name: ruff, pyright, pytest
    runs-on: ubuntu-latest
    steps:
      - run: uv run pytest
""".lstrip(),
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "shadow-check" for finding in report.findings)


def test_pyright_ignore_comment_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "tools/ci/tests/test_sample.py",
        "def test_alpha() -> None:\n    assert True  # pyright: ignore\n\n"
        "def test_beta() -> None:\n    assert True\n",
    )
    report = compare_trees(base, head)
    assert any("pyright: ignore" in finding.detail for finding in report.findings)


def test_pyright_ignore_rule_comment_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "tools/ci/tests/test_sample.py",
        "def test_alpha() -> None:\n"
        "    assert True  # pyright: ignore[reportAssignmentType]\n\n"
        "def test_beta() -> None:\n    assert True\n",
    )
    report = compare_trees(base, head)
    assert any("pyright: ignore" in finding.detail for finding in report.findings)


def test_ruff_file_noqa_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "tools/ci/tests/test_sample.py", "# ruff: noqa\n" + BASE_TEST)
    report = compare_trees(base, head)
    assert any(finding.rule == "ruff-noqa" for finding in report.findings)


@pytest.mark.parametrize(
    "header",
    [
        "# flake8: noqa\n",
        "#flake8:noqa\n",
        "# flake8: noqa: F401\n",
        "# flake8 : noqa\n",
    ],
)
def test_flake8_file_noqa_fails(tmp_path: Path, header: str) -> None:
    base, head = _pair(tmp_path)
    _write(head, "tools/ci/tests/test_sample.py", header + BASE_TEST)
    report = compare_trees(base, head)
    assert any(finding.rule == "ruff-noqa" for finding in report.findings)


def test_ruff_inline_noqa_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "tools/ci/tests/test_sample.py",
        "def test_alpha() -> None:\n    assert True  # noqa\n\n"
        "def test_beta() -> None:\n    assert True\n",
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "ruff-noqa" for finding in report.findings)


def test_invalid_nested_pyproject_fails_closed(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "tools/archgate/fixtures/ag03_negative_bad_pyproject/components/alpha/pyproject.toml",
        "this is not valid toml [[[\n",
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "unparseable-config" for finding in report.findings)
    assert "无法解析" in format_report(report)


def test_unchanged_invalid_pyproject_does_not_crash(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    bad = "this is not valid toml [[[\n"
    relative = "tools/archgate/fixtures/ag03_negative_bad_pyproject/components/alpha/pyproject.toml"
    _write(base, relative, bad)
    _write(head, relative, bad)
    _write(head, "tools/ci/weaken.py", "VALUE = 2\n")
    report = compare_trees(base, head)
    assert not any(finding.rule == "unparseable-config" for finding in report.findings)
    assert any("跳过无法解析且与 main 相同的配置" in note for note in report.notes)


def test_pyright_basic_header_after_long_preamble_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    preamble = "\n".join(f"# note {index}" for index in range(8))
    _write(
        head,
        "tools/ci/tests/test_sample.py",
        preamble + "\n# pyright: basic\n" + BASE_TEST,
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "pyright-downgrade" for finding in report.findings)


def test_pyright_execution_environment_downgrade_in_pyproject_fails(
    tmp_path: Path,
) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT
        + "\n[[tool.pyright.executionEnvironments]]\n"
        + 'root = "."\nextraPaths = ["."]\nreportAssignmentType = "none"\n',
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "pyright-downgrade" for finding in report.findings)


def test_pyright_execution_environment_downgrade_in_pyrightconfig_fails(
    tmp_path: Path,
) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyrightconfig.json",
        '{"typeCheckingMode":"strict","executionEnvironments":['
        '{"root":".","extraPaths":["."],"reportAssignmentType":"none"}]}\n',
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "pyright-downgrade" for finding in report.findings)


def test_harmless_nested_conftest_passes(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "components/demo/tests/conftest.py", "import pytest\n")
    report = compare_trees(base, head)
    assert report.skipped is False
    assert not any(finding.rule == "nested-tool-config" for finding in report.findings)
    assert not any(finding.rule == "conftest-hooks" for finding in report.findings)
    assert report.failed is False


def test_nested_conftest_ignore_collect_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "components/demo/tests/conftest.py",
        "def pytest_ignore_collect(collection_path, config):\n    return True\n",
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "conftest-hooks" for finding in report.findings)


def test_nested_conftest_collect_ignore_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "components/demo/tests/conftest.py",
        "collect_ignore = ['test_sample.py']\n",
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "conftest-hooks" for finding in report.findings)


@pytest.mark.parametrize(
    ("relative", "content"),
    [
        (
            "tools/ci/weaken.py",
            '# pyright: reportAssignmentType=false\nz: int = "a"\n',
        ),
        (
            "tools/ci/weaken.py",
            '# pyright: reportAssignmentType = false\nz: int = "a"\n',
        ),
        (
            "tools/ci/weaken.py",
            'VALUE = 1\n# pyright: reportAssignmentType=false\nz: int = "a"\n',
        ),
        (
            "tools/ci/tests/test_sample.py",
            "# pyright: reportAssignmentType=none\n" + BASE_TEST,
        ),
        (
            "tools/ci/tests/test_sample.py",
            "# pyright: reportAssignmentType=information\n" + BASE_TEST,
        ),
        (
            "tools/ci/tests/test_sample.py",
            "# pyright: reportAssignmentType=warning\n" + BASE_TEST,
        ),
        (
            "tools/ci/tests/test_sample.py",
            "# pyright: strict, reportAssignmentType=false\n" + BASE_TEST,
        ),
        (
            "tools/ci/tests/test_sample.py",
            "# pyright: reportUnusedImport = none, reportAssignmentType = warning\n" + BASE_TEST,
        ),
    ],
)
def test_pyright_file_rule_override_fails(tmp_path: Path, relative: str, content: str) -> None:
    base, head = _pair(tmp_path)
    _write(head, relative, content)
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "pyright-downgrade" for finding in report.findings)


def test_pyright_strict_file_comment_passes(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "tools/ci/tests/test_sample.py",
        "# pyright: strict\n" + BASE_TEST,
    )
    report = compare_trees(base, head)
    assert report.skipped is False
    assert not any(finding.rule == "pyright-downgrade" for finding in report.findings)
    assert report.failed is False


def test_changed_pyright_file_comment_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        base,
        "tools/ci/tests/test_sample.py",
        "# pyright: strict\n" + BASE_TEST,
    )
    _write(
        head,
        "tools/ci/tests/test_sample.py",
        "# pyright: reportAssignmentType=false\n" + BASE_TEST,
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "pyright-downgrade" for finding in report.findings)


def test_shadow_required_check_trailing_whitespace_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        ".github/workflows/shadow.yml",
        """
name: shadow
on:
  pull_request:
jobs:
  fake:
    name: "ruff, pyright, pytest "
    runs-on: ubuntu-latest
    steps:
      - run: echo ok
""".lstrip(),
    )
    report = compare_trees(base, head)
    assert any(finding.rule == "shadow-check" for finding in report.findings)


def test_collect_node_ids_ignores_quiet_addopts(tmp_path: Path) -> None:
    base, _head = _pair(tmp_path)
    node_ids, error = collect_test_node_ids(base)
    assert error is None
    assert "tools/ci/tests/test_sample.py::test_alpha" in node_ids
    assert "tools/ci/tests/test_sample.py::test_beta" in node_ids


def test_deleted_test_fails_when_pyproject_addopts_is_quiet(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "tools/ci/tests/test_sample.py",
        "def test_alpha() -> None:\n    assert True\n",
    )
    report = compare_trees(base, head)
    assert report.failed is True
    details = " ".join(
        finding.detail for finding in report.findings if finding.rule == "collected-tests"
    )
    assert "test_beta" in details


def test_collect_node_ids_from_this_repository() -> None:
    repo_root = Path(__file__).resolve().parents[3]
    node_ids, error = collect_test_node_ids(repo_root)
    assert error is None
    assert node_ids
    assert (
        "tools/ci/tests/test_repo_guard.py::test_workflow_does_not_contain_assembled_fake_tokens"
        in node_ids
    )


def _pyright_downgrade_comment() -> str:
    return "# pyright: " + "reportAssignmentType=false"


def test_ruff_toml_lint_exclude_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "ruff.toml",
        '[lint]\nselect = ["E", "F", "I"]\nexclude = ["*"]\n',
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "ruff-rules" for finding in report.findings)
    assert any("exclude" in finding.detail for finding in report.findings)


def test_pyproject_ruff_lint_exclude_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace(
            'select = ["E", "F", "I"]',
            'select = ["E", "F", "I"]\nexclude = ["*"]',
        ),
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any("exclude" in finding.detail for finding in report.findings)


def test_ruff_format_exclude_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "ruff.toml", '[lint]\nselect = ["E", "F", "I"]\n[format]\nexclude = ["*"]\n')
    report = compare_trees(base, head)
    assert report.failed is True
    assert any("exclude" in finding.detail for finding in report.findings)


def test_pyproject_ruff_format_exclude_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT + '\n[tool.ruff.format]\nexclude = ["*"]\n',
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any("exclude" in finding.detail for finding in report.findings)


def test_ruff_lint_ignore_and_per_file_ignores_fail(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "ruff.toml",
        '[lint]\nselect = ["E", "F", "I"]\nignore = ["F401"]\n'
        'extend-ignore = ["E501"]\n'
        'per-file-ignores = { "tools/ci/weaken.py" = ["F401"] }\n'
        'extend-per-file-ignores = { "tools/ci/tests/*" = ["E501"] }\n',
    )
    report = compare_trees(base, head)
    assert report.failed is True
    details = " ".join(finding.detail for finding in report.findings)
    assert "ignore" in details
    assert "per-file-ignores" in details


def test_ruff_lint_select_narrowing_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "ruff.toml", '[lint]\nselect = ["E"]\n')
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "ruff-rules" for finding in report.findings)
    assert any("F" in finding.detail or "I" in finding.detail for finding in report.findings)


def test_root_ruff_toml_overriding_pyproject_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "ruff.toml", '[lint]\nselect = ["E", "F", "I"]\nexclude = ["tools"]\n')
    report = compare_trees(base, head)
    assert report.failed is True
    assert any("effective root" in finding.detail for finding in report.findings)


def test_root_dot_ruff_toml_takes_precedence_over_ruff_toml(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    preserved = '[lint]\nselect = ["E", "F", "I"]\n'
    _write(base, "ruff.toml", preserved)
    _write(head, "ruff.toml", preserved)
    _write(head, ".ruff.toml", '[lint]\nselect = ["E"]\n')
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "ruff-rules" for finding in report.findings)


def test_added_ruff_toml_preserving_select_passes(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "ruff.toml", '[lint]\nselect = ["E", "F", "I"]\n')
    report = compare_trees(base, head)
    assert not any(finding.rule == "ruff-rules" for finding in report.findings)


def test_nested_ruff_toml_select_override_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "pkg/ruff.toml", '[lint]\nselect = ["E"]\n')
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "nested-tool-config" for finding in report.findings)
    assert any("select" in finding.detail for finding in report.findings)


def test_ruff_top_level_extend_change_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(base, "ruff.toml", 'extend = "base-ruff.toml"\n[lint]\nselect = ["E", "F", "I"]\n')
    _write(head, "ruff.toml", 'extend = "other-ruff.toml"\n[lint]\nselect = ["E", "F", "I"]\n')
    _write(base, "base-ruff.toml", "")
    _write(head, "other-ruff.toml", "")
    report = compare_trees(base, head)
    assert report.failed is True
    assert any("extend 指向其他配置" in finding.detail for finding in report.findings)


def test_deleted_pytest_ini_options_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace(
            '[tool.pytest.ini_options]\ntestpaths = ["tools/ci/tests"]\naddopts = ["-q"]\n\n',
            "",
        ),
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "pytest-config" for finding in report.findings)


def test_emptied_pytest_ini_options_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace(
            'testpaths = ["tools/ci/tests"]\naddopts = ["-q"]\n',
            "",
        ),
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "pytest-config" for finding in report.findings)


def test_deleted_pytest_ini_options_falls_back_to_tox_ini_filters(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace(
            '[tool.pytest.ini_options]\ntestpaths = ["tools/ci/tests"]\naddopts = ["-q"]\n\n',
            "",
        ),
    )
    _write(
        head,
        "tox.ini",
        "[pytest]\naddopts = --deselect tools/ci/tests/test_sample.py::test_beta\n",
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "pytest-filter-args" for finding in report.findings)
    assert any("tox.ini" in finding.detail for finding in report.findings)


def test_deleted_pytest_ini_options_falls_back_to_setup_cfg_filters(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace(
            '[tool.pytest.ini_options]\ntestpaths = ["tools/ci/tests"]\naddopts = ["-q"]\n\n',
            "",
        ),
    )
    _write(head, "setup.cfg", "[tool:pytest]\naddopts = -k test_alpha\n")
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "pytest-filter-args" for finding in report.findings)
    assert any("setup.cfg" in finding.detail for finding in report.findings)


def test_root_pytest_ini_with_filters_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "pytest.ini", "[pytest]\naddopts = -k test_alpha\n")
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "pytest-filter-args" for finding in report.findings)
    assert any("pytest.ini" in finding.detail for finding in report.findings)


def test_unchanged_pytest_ini_options_passes(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "tools/ci/weaken.py", "VALUE = 1\n")
    report = compare_trees(base, head)
    assert not any(finding.rule == "pytest-config" for finding in report.findings)
    assert not any(finding.rule == "pytest-filter-args" for finding in report.findings)


def test_pyright_comment_in_docstring_passes(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    marker = _pyright_downgrade_comment()
    _write(
        head,
        "tools/ci/weaken.py",
        'def _doc() -> None:\n    """\n    ' + marker + '\n    """\n    return None\n',
    )
    report = compare_trees(base, head)
    assert report.skipped is False
    assert not any(finding.rule == "pyright-downgrade" for finding in report.findings)
    assert report.failed is False


def test_pyright_comment_in_string_literal_passes(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    marker = _pyright_downgrade_comment()
    _write(head, "tools/ci/weaken.py", "TEXT = '''\n" + marker + "\n'''\n")
    report = compare_trees(base, head)
    assert not any(finding.rule == "pyright-downgrade" for finding in report.findings)
    assert report.failed is False


def test_real_pyright_comment_still_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "tools/ci/weaken.py", _pyright_downgrade_comment() + "\nVALUE = 1\n")
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "pyright-downgrade" for finding in report.findings)


@pytest.mark.parametrize(
    ("relative", "content"),
    [
        ("pytest.ini", "[pytest]\ntestpaths = tools/archgate/tests\n"),
        (".pytest.ini", "[pytest]\ntestpaths = tools/archgate/tests\n"),
        ("pytest.toml", '[pytest]\ntestpaths = ["tools/archgate/tests"]\n'),
        (".pytest.toml", '[pytest]\ntestpaths = ["tools/archgate/tests"]\n'),
        ("tox.ini", "[pytest]\ntestpaths = tools/archgate/tests\n"),
        ("setup.cfg", "[tool:pytest]\ntestpaths = tools/archgate/tests\n"),
    ],
)
def test_new_pytest_config_file_fails(tmp_path: Path, relative: str, content: str) -> None:
    base, head = _pair(tmp_path)
    extra = "def test_archgate() -> None:\n    assert True\n"
    _write(base, "tools/archgate/tests/test_archgate.py", extra)
    _write(head, "tools/archgate/tests/test_archgate.py", extra)
    _write(head, relative, content)
    report = compare_trees(base, head)
    assert report.skipped is False
    assert report.failed is True
    assert any(
        finding.rule in {"pytest-config", "collected-tests", "pytest-testpaths"}
        for finding in report.findings
    )


def test_gitignore_hiding_weaken_py_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, ".gitignore", "tools/ci/weaken.py\n")
    report = compare_trees(base, head)
    assert report.skipped is False
    assert report.failed is True
    assert any(finding.rule == "ruff-scope" for finding in report.findings)


def test_ruff_include_narrowed_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "docs/example.py", "VALUE = 1\n")
    _write(base, "docs/example.py", "VALUE = 1\n")
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace(
            "[tool.ruff.lint]",
            '[tool.ruff]\ninclude = ["docs/*.py"]\n\n[tool.ruff.lint]',
        ),
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule in {"ruff-rules", "ruff-scope"} for finding in report.findings)


def test_ruff_toml_include_narrowed_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "ruff.toml", 'include = ["docs/*.py"]\n[lint]\nselect = ["E", "F", "I"]\n')
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule in {"ruff-rules", "ruff-scope"} for finding in report.findings)


def test_ruff_extend_include_with_narrow_include_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace(
            "[tool.ruff.lint]",
            "[tool.ruff]\n"
            'include = ["docs/*.py"]\n'
            'extend-include = ["tools/ci/tests/*.py"]\n\n'
            "[tool.ruff.lint]",
        ),
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(
        "extend-include" in finding.detail or finding.rule == "ruff-scope"
        for finding in report.findings
    )


def test_ruff_respect_gitignore_false_passes(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace(
            "[tool.ruff.lint]",
            "[tool.ruff]\nrespect-gitignore = false\n\n[tool.ruff.lint]",
        ),
    )
    report = compare_trees(base, head)
    assert not any(
        "respect-gitignore 被设为 false" in finding.detail for finding in report.findings
    )
    assert not any(finding.rule == "ruff-scope" for finding in report.findings)


def test_ruff_force_exclude_enabled_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace(
            "[tool.ruff.lint]",
            "[tool.ruff]\n"
            "force-exclude = true\n"
            'exclude = ["tools/ci/weaken.py"]\n\n'
            "[tool.ruff.lint]",
        ),
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule in {"ruff-rules", "ruff-scope"} for finding in report.findings)


def test_dot_ignore_hiding_python_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, ".ignore", "*.py\n")
    report = compare_trees(base, head)
    assert report.skipped is False
    assert report.failed is True
    assert any(finding.rule == "ruff-scope" for finding in report.findings)


def test_nested_dot_ignore_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "tools/.ignore", "*.py\n")
    report = compare_trees(base, head)
    assert report.skipped is False
    assert report.failed is True


def test_pytest_toml_addopts_override_ini_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "tools/ci/tests/test_noop.py", "def test_noop() -> None:\n    assert True\n")
    _write(
        head,
        "pytest.toml",
        "[pytest]\n"
        'testpaths = ["tools/ci/tests"]\n'
        'pythonpath = ["."]\n'
        'addopts = ["-q", "-o", "python_files=test_noop.py"]\n',
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "pytest-config" for finding in report.findings)
    assert any(
        finding.rule in {"pytest-filter-args", "collected-tests"} for finding in report.findings
    )


def test_pytest_addopts_dangerous_flags_fail(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace(
            'addopts = ["-q"]',
            'addopts = ["-q", "--override-ini", "python_files=test_noop.py"]',
        ),
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "pytest-filter-args" for finding in report.findings)


def test_native_tool_pytest_table_narrowing_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    extra = "def test_archgate() -> None:\n    assert True\n"
    _write(base, "tools/archgate/tests/test_archgate.py", extra)
    _write(head, "tools/archgate/tests/test_archgate.py", extra)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace(
            '[tool.pytest.ini_options]\ntestpaths = ["tools/ci/tests"]\naddopts = ["-q"]\n',
            '[tool.pytest]\ntestpaths = ["tools/archgate/tests"]\n',
        ),
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(
        finding.rule in {"collected-tests", "pytest-testpaths", "pytest-config"}
        for finding in report.findings
    )


def test_pytest_python_files_change_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace(
            'addopts = ["-q"]',
            'addopts = ["-q"]\npython_files = ["test_noop.py"]',
        ),
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any("python_files" in finding.detail for finding in report.findings)


def test_pytest_norecursedirs_change_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace(
            'addopts = ["-q"]',
            'addopts = ["-q"]\nnorecursedirs = ["tests"]',
        ),
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any("norecursedirs" in finding.detail for finding in report.findings)


def test_ruff_select_empty_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace('select = ["E", "F", "I"]', "select = []"),
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "ruff-rules" for finding in report.findings)


def test_ruff_ignore_all_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace(
            'select = ["E", "F", "I"]',
            'select = ["E", "F", "I"]\nignore = ["ALL"]',
        ),
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any("ignore" in finding.detail for finding in report.findings)


def test_git_info_exclude_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    exclude = head / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    exclude.write_text("tools/ci/weaken.py\n", encoding="utf-8")
    report = compare_trees(base, head)
    assert report.skipped is False
    assert report.failed is True
    assert any(finding.rule == "ruff-scope" for finding in report.findings)


def test_core_excludes_file_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "excludes.txt", "tools/ci/weaken.py\n")
    subprocess.run(
        ["git", "config", "core.excludesFile", "excludes.txt"],
        cwd=head,
        check=True,
        capture_output=True,
    )
    report = compare_trees(base, head)
    assert report.skipped is False
    assert report.failed is True
    assert any("excludesFile" in finding.detail for finding in report.findings)


def test_symlinked_directory_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    target = head / "shadow-tests"
    target.mkdir()
    (head / "tools" / "ci" / "linked-tests").symlink_to(target)
    report = compare_trees(base, head)
    assert report.skipped is False
    assert report.failed is True
    assert any("符号链接" in finding.detail for finding in report.findings)


def test_gitignore_hiding_new_force_tracked_py_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "tools/ci/hidden.py", "VALUE = 1\n")
    _write(head, ".gitignore", "tools/ci/hidden.py\n")
    subprocess.run(
        ["git", "add", "-f", "tools/ci/hidden.py"],
        cwd=head,
        check=True,
        capture_output=True,
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "ruff-scope" for finding in report.findings)


def test_dot_ignore_future_pattern_fails_closed(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, ".ignore", "future-dir/\n")
    report = compare_trees(base, head)
    assert report.skipped is False
    assert report.failed is True
    assert any("新增 .ignore" in finding.detail for finding in report.findings)


def test_nested_dot_ignore_future_pattern_fails_closed(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(head, "pkg/.ignore", "later/**\n")
    report = compare_trees(base, head)
    assert report.skipped is False
    assert report.failed is True
    assert any("新增 .ignore" in finding.detail for finding in report.findings)


@pytest.mark.parametrize(
    "addopts",
    [
        '["-q", "-oxfail_strict=false"]',
        '["-q", "-cfoo.ini"]',
        '["-q", "-pno:cacheprovider"]',
        '["-q", "--override-ini=python_files=test_noop.py"]',
        '["-q", "--rootdir=tools"]',
        '["-q", "--confcutdir=tools/ci"]',
        '["-q", "--noconftest"]',
        '["-q", "--ignore=tools/ci/tests"]',
        '["-q", "--ignore-glob=test_*.py"]',
        '["-q", "--deselect=tools/ci/tests/test_sample.py::test_beta"]',
        '["-q", "-ktest_alpha"]',
        '["-q", "-mnot_slow"]',
        '["-qoxfail_strict=false"]',
        '["-qc", "x.ini"]',
        '["-pno:cacheprovider"]',
        '["-qp", "x"]',
        '["-xoxfail_strict=false"]',
        '["-lcfoo.ini"]',
        '["-svpno:cacheprovider"]',
        '["-q", "--co"]',
        '["-q", "--collect-only"]',
        '["-q", "--setup-plan"]',
        '["-q", "--setup-only"]',
    ],
)
def test_joined_addopts_filters_fail(tmp_path: Path, addopts: str) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace('addopts = ["-q"]', f"addopts = {addopts}"),
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "pytest-filter-args" for finding in report.findings)


@pytest.mark.parametrize(
    "addopts",
    [
        '["-q", "-rp"]',
        '["-q", "-rA"]',
        '["-q", "-rfEp"]',
        '["-qrp"]',
        '["-qrA"]',
        '["-q", "-W", "ignore::DeprecationWarning"]',
        '["-q", "--tb=short"]',
        '["-q", "--tb", "short"]',
        '["-qq"]',
        '["-vv"]',
    ],
)
def test_safe_addopts_clusters_pass(tmp_path: Path, addopts: str) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace('addopts = ["-q"]', f"addopts = {addopts}"),
    )
    report = compare_trees(base, head)
    assert not any(finding.rule == "pytest-filter-args" for finding in report.findings)
    assert report.failed is False


def test_removed_comment_ban_gate_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(base, "tools/ci/comment_ban.py", "VALUE = 1\n")
    _write(base, "tools/ci/check.py", "python -m tools.ci.comment_ban\n")
    _write(head, "tools/ci/check.py", "python -m tools.ci.comment_ban\n")
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "comment-ban-removed" for finding in report.findings)


def test_unwired_comment_ban_gate_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(base, "tools/ci/comment_ban.py", "VALUE = 1\n")
    _write(head, "tools/ci/comment_ban.py", "VALUE = 1\n")
    _write(base, "tools/ci/check.py", "python -m tools.ci.comment_ban\n")
    _write(head, "tools/ci/check.py", "print('gate removed')\n")
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "comment-ban-unwired" for finding in report.findings)


def test_removed_md_guard_gate_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(base, "tools/ci/md_guard.py", "VALUE = 1\n")
    _write(base, "tools/ci/check.py", "python -m tools.ci.md_guard\n")
    _write(head, "tools/ci/check.py", "python -m tools.ci.md_guard\n")
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "md-guard-removed" for finding in report.findings)


def test_unwired_md_guard_gate_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(base, "tools/ci/md_guard.py", "VALUE = 1\n")
    _write(head, "tools/ci/md_guard.py", "VALUE = 1\n")
    _write(base, "tools/ci/check.py", "python -m tools.ci.md_guard\n")
    _write(head, "tools/ci/check.py", "print('gate removed')\n")
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "md-guard-unwired" for finding in report.findings)


def test_removed_import_guard_gate_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(base, "tools/ci/import_guard.py", "VALUE = 1\n")
    _write(base, "tools/ci/check.py", "python -m tools.ci.import_guard\n")
    _write(head, "tools/ci/check.py", "python -m tools.ci.import_guard\n")
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "import-guard-removed" for finding in report.findings)


def test_unwired_import_guard_gate_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(base, "tools/ci/import_guard.py", "VALUE = 1\n")
    _write(head, "tools/ci/import_guard.py", "VALUE = 1\n")
    _write(base, "tools/ci/check.py", "python -m tools.ci.import_guard\n")
    _write(head, "tools/ci/check.py", "print('gate removed')\n")
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "import-guard-unwired" for finding in report.findings)


def test_removed_ruff_tid252_and_plc0415_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    selected = """
[tool.ruff.lint]
select = ["E", "F", "I", "TID252", "PLC0415"]

[tool.pytest.ini_options]
testpaths = ["tools/ci/tests"]
addopts = ["-q"]

[tool.pyright]
typeCheckingMode = "strict"
""".lstrip()
    dropped = """
[tool.ruff.lint]
select = ["E", "F", "I"]

[tool.pytest.ini_options]
testpaths = ["tools/ci/tests"]
addopts = ["-q"]

[tool.pyright]
typeCheckingMode = "strict"
""".lstrip()
    _write(base, "pyproject.toml", selected)
    _write(head, "pyproject.toml", dropped)
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "ruff-rules" for finding in report.findings)
    details = " ".join(finding.detail for finding in report.findings)
    assert "TID252" in details
    assert "PLC0415" in details


def test_toml_list_addopts_quote_differential_fails(tmp_path: Path) -> None:
    base, head = _pair(tmp_path)
    _write(
        head,
        "pyproject.toml",
        BASE_PYPROJECT.replace(
            'addopts = ["-q"]',
            'addopts = ["-q", "-W", "ignore:\'", "--co", "-W", "ignore:\'"]',
        ),
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "pytest-filter-args" for finding in report.findings)
