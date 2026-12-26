"""AG-07, AG-08, and AG-09 coverage that stays out of test_archgate.py."""

from __future__ import annotations

import shutil
from pathlib import Path

from tools.archgate.engine import check_repo
from tools.archgate.tests.conftest import FIXTURES, REPO_ROOT, run_archgate


def _fake_github_pat() -> str:
    return "gh" + "p_" + ("A" * 36)


def _fake_fine_grained_pat() -> str:
    return "github" + "_pat_" + ("B" * 22)


def _fake_aws_key() -> str:
    return "AKIA" + ("C" * 16)


def _fake_anthropic_key() -> str:
    return "sk-" + "ant-" + ("d" * 24)


def _fake_openai_key() -> str:
    return "sk-" + ("e" * 32)


def _fake_slack_token() -> str:
    return "xox" + "b-" + ("f" * 16)


def _fake_private_key_header() -> str:
    return "-" * 5 + "BEGIN " + "RSA " + "PRIVATE" + " KEY" + "-" * 5


def _fake_personal_dsh_path() -> str:
    return "/" + "Users/example/DSH_HOME/session.json"


def test_live_repo_ag07_ag08_pass_and_ag09_does_not_fail() -> None:
    result = check_repo(REPO_ROOT)
    assert result.ok, [violation.format() for violation in result.violations]
    assert not any(item.rule_id in {"AG-07", "AG-08"} for item in result.violations)
    completed = run_archgate(REPO_ROOT)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "AG-07..AG-08 passed" in completed.stdout
    assert "AG-09 warning-only" in completed.stdout


def test_ag07_clean_tree_passes(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("no secrets here\n", encoding="utf-8")
    result = check_repo(tmp_path)
    assert result.ok, [violation.format() for violation in result.violations]
    completed = run_archgate(tmp_path)
    assert completed.returncode == 0, completed.stdout + completed.stderr


def test_ag07_runtime_fake_secrets_are_rejected(tmp_path: Path) -> None:
    samples = {
        "github.txt": _fake_github_pat(),
        "github-pat.txt": _fake_fine_grained_pat(),
        "aws.txt": _fake_aws_key(),
        "anthropic.txt": _fake_anthropic_key(),
        "openai.txt": _fake_openai_key(),
        "slack.txt": _fake_slack_token(),
        "key.pem": _fake_private_key_header() + "\nZmFrZQ==\n",
        "dsh.txt": _fake_personal_dsh_path(),
    }
    for name, secret in samples.items():
        root = tmp_path / name
        root.mkdir()
        (root / "leak.txt").write_text(secret + "\n", encoding="utf-8")
        result = check_repo(root)
        assert not result.ok, name
        assert any(item.rule_id == "AG-07" for item in result.violations), name
        completed = run_archgate(root)
        assert completed.returncode != 0, name
        assert "AG-07" in completed.stdout, completed.stdout
        leaked = secret.splitlines()[0]
        assert leaked not in completed.stdout
        assert leaked not in completed.stderr


def test_ag08_absent_contracts_pass(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("s0\n", encoding="utf-8")
    result = check_repo(tmp_path)
    assert result.ok, [violation.format() for violation in result.violations]


def test_ag08_empty_contracts_dir_passes(tmp_path: Path) -> None:
    (tmp_path / "contracts").mkdir()
    result = check_repo(tmp_path)
    assert result.ok, [violation.format() for violation in result.violations]


def test_ag08_positive_fixture_passes() -> None:
    root = FIXTURES / "ag08_positive"
    result = check_repo(root)
    assert result.ok, [violation.format() for violation in result.violations]
    completed = run_archgate(root)
    assert completed.returncode == 0, completed.stdout + completed.stderr


def test_ag08_malformed_json_fixture_fails() -> None:
    root = FIXTURES / "ag08_negative_malformed_json"
    result = check_repo(root)
    assert not result.ok
    assert any(item.rule_id == "AG-08" for item in result.violations)
    completed = run_archgate(root)
    assert completed.returncode != 0
    assert "AG-08" in completed.stdout


def test_ag08_unlisted_contract_fixture_fails() -> None:
    root = FIXTURES / "ag08_negative_unlisted"
    result = check_repo(root)
    assert not result.ok
    assert any(item.rule_id == "AG-08" for item in result.violations)


def test_ag08_missing_listed_file_fixture_fails() -> None:
    root = FIXTURES / "ag08_negative_missing_file"
    result = check_repo(root)
    assert not result.ok
    assert any(item.rule_id == "AG-08" for item in result.violations)


def test_ag08_tmp_malformed_yaml_fails(tmp_path: Path) -> None:
    contracts = tmp_path / "contracts"
    contracts.mkdir()
    (contracts / "manifest.yaml").write_text("schema_version: [\n", encoding="utf-8")
    result = check_repo(tmp_path)
    assert not result.ok
    assert any(item.rule_id == "AG-08" for item in result.violations)


def test_ag09_clean_tree_emits_no_warning(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("clean\n", encoding="utf-8")
    result = check_repo(tmp_path)
    assert result.ok
    assert result.warnings == ()
    completed = run_archgate(tmp_path)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "WARNING" not in completed.stdout


def test_ag09_downgrade_warns_without_failing_exit(tmp_path: Path) -> None:
    rules_dir = tmp_path / "tools" / "archgate" / "rules"
    rules_dir.mkdir(parents=True)
    (rules_dir / "__init__.py").write_text(
        "RULES = (check_ag01, check_ag02, check_ag03, check_ag04, check_ag05, check_ag06)\n",
        encoding="utf-8",
    )
    result = check_repo(tmp_path)
    assert result.ok, [violation.format() for violation in result.violations]
    assert any(item.rule_id == "AG-09" for item in result.warnings)
    completed = run_archgate(tmp_path)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "WARNING AG-09" in completed.stdout
    assert "AG-09 warning-only" in completed.stdout


def test_ag05_testing_root_is_allowed(tmp_path: Path) -> None:
    tests = tmp_path / "testing" / "chat_c1" / "tests"
    tests.mkdir(parents=True)
    (tests / "test_ok.py").write_text("def test_ok() -> None:\n    assert True\n", encoding="utf-8")
    result = check_repo(tmp_path)
    assert not any(item.rule_id == "AG-05" for item in result.violations)


def test_ag05_repo_root_tests_still_rejected(tmp_path: Path) -> None:
    (tmp_path / "test_loose.py").write_text(
        "def test_loose() -> None:\n    assert True\n",
        encoding="utf-8",
    )
    result = check_repo(tmp_path)
    assert any(item.rule_id == "AG-05" for item in result.violations)


def test_ag06_allows_contract_generated_python(tmp_path: Path) -> None:
    generated = tmp_path / "contracts" / "generated" / "python"
    generated.mkdir(parents=True)
    (generated / "chat_c1.py").write_text("PROTOCOL = 'CHAT-C1/v0'\n", encoding="utf-8")
    result = check_repo(tmp_path)
    assert not any(
        item.rule_id == "AG-06" and "generated" in item.path for item in result.violations
    )


def test_ag08_schema_mutation_without_regen_fails(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    shutil.copytree(REPO_ROOT / "contracts", repo / "contracts")
    schema = repo / "contracts" / "schemas" / "chat-c1.v0.schema.json"
    schema.write_text(
        schema.read_text(encoding="utf-8").replace('"BUSY"', '"BUSY2"', 1),
        encoding="utf-8",
    )
    result = check_repo(repo)
    assert not result.ok
    assert any(item.rule_id == "AG-08" for item in result.violations)
    completed = run_archgate(repo)
    assert completed.returncode == 1
    assert "AG-08" in completed.stdout


def test_ag09_quarantine_without_expiry_warns(tmp_path: Path) -> None:
    catalog = tmp_path / "testing" / "catalog"
    catalog.mkdir(parents=True)
    (catalog / "cases.yaml").write_text(
        """\
schema_version: 1
cases:
  - id: demo-case
    path: tools/ci/tests/test_demo.py
    lane: L0
    status: quarantined
    participants:
      real: []
    quarantine:
      issue: "#2"
""",
        encoding="utf-8",
    )
    result = check_repo(tmp_path)
    assert result.ok, [violation.format() for violation in result.violations]
    assert any(item.rule_id == "AG-09" for item in result.warnings)
    completed = run_archgate(tmp_path)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "WARNING AG-09" in completed.stdout
