from __future__ import annotations

from pathlib import Path

from tools.ci.weaken import compare_trees, format_report, is_protected_path

BASE_PYPROJECT = """
[tool.ruff.lint]
select = ["E", "F", "I"]

[tool.pytest.ini_options]
testpaths = ["tools/ci/tests"]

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
jobs:
  repo-guard:
    name: repo-guard
    runs-on: ubuntu-latest
    steps:
      - run: uv run python -m tools.ci.repo_guard --base . --head ../pr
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
    _write(root, "README.md", "base\n")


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
    assert is_protected_path("tox.ini")
    assert is_protected_path("setup.cfg")
    assert is_protected_path("ruff.toml")
    assert is_protected_path(".ruff.toml")
    assert is_protected_path("pyrightconfig.json")
    assert is_protected_path(".pre-commit-config.yaml")
    assert is_protected_path("conftest.py")
    assert is_protected_path("tools/ci/tests/conftest.py")
    assert is_protected_path("components/demo/conftest.py")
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
    _write(head, "pyproject.toml", BASE_PYPROJECT + "\npythonVersion = \"3.12\"\n")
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
        "def pytest_collection_modifyitems(config, items):\n"
        "    items.clear()\n",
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
            'testpaths = ["tools/ci/tests"]',
            'testpaths = ["tools/ci/tests"]\n'
            'addopts = ["--deselect", "tools/ci/tests/test_sample.py::test_beta"]',
        ),
    )
    report = compare_trees(base, head)
    assert report.failed is True
    assert any(finding.rule == "pytest-filter-args" for finding in report.findings)
    assert any(finding.rule == "collected-tests" for finding in report.findings)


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
    assert any(finding.rule == "workflow-if" for finding in report.findings)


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
    assert any(finding.rule == "workflow-if" for finding in report.findings)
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
