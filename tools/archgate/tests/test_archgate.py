"""Positive and negative fixtures for AG-01 through AG-06."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tools.archgate.engine import check_repo
from tools.archgate.paths import MAX_FILE_BYTES
from tools.archgate.tests.conftest import FIXTURES, REPO_ROOT, run_archgate

POSITIVE_FIXTURES: tuple[str, ...] = (
    "empty_repo",
    "ag01_positive",
    "ag02_positive",
    "ag02_positive_components_public_api",
    "ag02_positive_scoped_call",
    "ag02_positive_public_attr_arg",
    "ag02_positive_public_annotation",
    "ag02_positive_lambda_shadow",
    "ag02_positive_local_shadow",
    "ag02_positive_stdlib_arg",
    "ag02_positive_pytest_arg",
    "ag02_positive_jsonschema_arg",
    "ag02_positive_return_public_api",
    "ag02_positive_list_public_api",
    "ag03_positive",
    "ag04_positive",
    "ag05_positive",
    "ag06_positive",
)

NEGATIVE_FIXTURES: tuple[tuple[str, str], ...] = (
    ("ag01_negative_missing_toml", "AG-01"),
    ("ag01_negative_schema", "AG-01"),
    ("ag02_negative", "AG-02"),
    ("ag02_negative_star_import", "AG-02"),
    ("ag02_negative_relative_import", "AG-02"),
    ("ag02_negative_dynamic_import", "AG-02"),
    ("ag02_negative_dynamic_computed", "AG-02"),
    ("ag02_negative_syntax_error", "AG-02"),
    ("ag02_negative_outside_tools", "AG-02"),
    ("ag02_negative_alias_from_import", "AG-02"),
    ("ag02_negative_alias_dunder_assign", "AG-02"),
    ("ag02_negative_alias_attr_assign", "AG-02"),
    ("ag02_negative_getattr_import_module", "AG-02"),
    ("ag02_negative_alias_builtins_import", "AG-02"),
    ("ag02_negative_unpack_assign", "AG-02"),
    ("ag02_negative_walrus", "AG-02"),
    ("ag02_negative_default_arg", "AG-02"),
    ("ag02_negative_list_value", "AG-02"),
    ("ag02_negative_vars_lookup", "AG-02"),
    ("ag02_negative_partial", "AG-02"),
    ("ag02_negative_tuple_import_module", "AG-02"),
    ("ag02_negative_walrus_later", "AG-02"),
    ("ag02_negative_dunder_call", "AG-02"),
    ("ag02_negative_import_fromlist", "AG-02"),
    ("ag02_negative_import_attr", "AG-02"),
    ("ag02_negative_import_as_attr", "AG-02"),
    ("ag02_negative_import_module_attr", "AG-02"),
    ("ag03_negative_components_prefix", "AG-03"),
    ("ag02_negative_from_components", "AG-02"),
    ("ag02_negative_from_components_allowed_both", "AG-02"),
    ("ag02_negative_from_components_as", "AG-02"),
    ("ag02_negative_from_components_getattr", "AG-02"),
    ("ag02_negative_from_components_tools", "AG-02"),
    ("ag02_negative_import_components", "AG-02"),
    ("ag02_negative_dynamic_components", "AG-02"),
    ("ag02_negative_relative_dynamic", "AG-02"),
    ("ag02_negative_relative_dynamic_kw", "AG-02"),
    ("ag02_negative_relative_dynamic_alias", "AG-02"),
    ("ag03_negative_relative_dynamic", "AG-03"),
    ("ag02_negative_copy_assign", "AG-02"),
    ("ag02_negative_annotated_assign", "AG-02"),
    ("ag02_negative_walrus_import", "AG-02"),
    ("ag02_negative_unpack_import", "AG-02"),
    ("ag02_negative_for_import", "AG-02"),
    ("ag02_negative_with_import", "AG-02"),
    ("ag02_negative_default_package", "AG-02"),
    ("ag02_negative_vars_get_import_module", "AG-02"),
    ("ag02_negative_dict_get_import_module", "AG-02"),
    ("ag02_negative_vars_component_attr", "AG-02"),
    ("ag02_negative_getattr_alias", "AG-02"),
    ("ag02_negative_components_star", "AG-02"),
    ("ag02_negative_sys_modules", "AG-02"),
    ("ag02_negative_from_components_copy", "AG-02"),
    ("ag02_negative_from_components_walrus", "AG-02"),
    ("ag02_negative_from_components_unpack", "AG-02"),
    ("ag02_negative_from_components_default", "AG-02"),
    ("ag02_negative_from_components_list", "AG-02"),
    ("ag02_negative_from_components_dict", "AG-02"),
    ("ag02_negative_from_components_funcarg", "AG-02"),
    ("ag02_negative_from_components_classattr", "AG-02"),
    ("ag02_negative_components_alias", "AG-02"),
    ("ag02_negative_getattr_components", "AG-02"),
    ("ag02_negative_sys_modules_components", "AG-02"),
    ("ag02_negative_list_subscript", "AG-02"),
    ("ag02_negative_ternary", "AG-02"),
    ("ag02_negative_bool_or", "AG-02"),
    ("ag02_negative_lambda_arg", "AG-02"),
    ("ag02_negative_from_components_list_subscript", "AG-02"),
    ("ag02_negative_from_components_ternary", "AG-02"),
    ("ag02_negative_from_components_bool_or", "AG-02"),
    ("ag02_negative_components_ternary", "AG-02"),
    ("ag02_negative_sys_modules_alias", "AG-02"),
    ("ag02_negative_operator_attrgetter", "AG-02"),
    ("ag02_negative_operator_methodcaller", "AG-02"),
    ("ag02_negative_tuple_subscript", "AG-02"),
    ("ag02_negative_dict_subscript", "AG-02"),
    ("ag02_negative_star_unpack", "AG-02"),
    ("ag02_negative_cast_arg", "AG-02"),
    ("ag02_negative_bool_or_left", "AG-02"),
    ("ag02_negative_paren_binding", "AG-02"),
    ("ag02_negative_chained_assign", "AG-02"),
    ("ag02_negative_walrus_expr", "AG-02"),
    ("ag02_negative_vars_value", "AG-02"),
    ("ag02_negative_from_sys_modules", "AG-02"),
    ("ag02_negative_eval", "AG-02"),
    ("ag02_negative_exec", "AG-02"),
    ("ag02_negative_compile", "AG-02"),
    ("ag02_negative_builtins_getattr", "AG-02"),
    ("ag02_negative_sys_modules_as", "AG-02"),
    ("ag02_negative_print_module", "AG-02"),
    ("ag02_negative_import_submodule", "AG-02"),
    ("ag02_negative_vars_components", "AG-02"),
    ("ag02_negative_vars_components_get", "AG-02"),
    ("ag03_negative", "AG-03"),
    ("ag03_negative_relative_import", "AG-03"),
    ("ag03_negative_dynamic_import", "AG-03"),
    ("ag03_negative_alias_import_module", "AG-03"),
    ("ag03_negative_unpack_assign", "AG-03"),
    ("ag03_negative_walrus", "AG-03"),
    ("ag03_negative_bad_pyproject", "AG-03"),
    ("ag04_negative", "AG-04"),
    ("ag04_negative_quoted", "AG-04"),
    ("ag04_negative_bracket", "AG-04"),
    ("ag04_negative_insert_or_ignore", "AG-04"),
    ("ag04_negative_create_temp_table", "AG-04"),
    ("ag05_negative", "AG-05"),
    ("ag05_negative_dot_root", "AG-05"),
    ("ag05_negative_root_conftest", "AG-05"),
    ("ag06_negative", "AG-06"),
    ("ag06_negative_case", "AG-06"),
    ("ag06_negative_dsh", "AG-06"),
    ("ag06_negative_oversize", "AG-06"),
)


def test_live_repo_without_components_passes() -> None:
    result = check_repo(REPO_ROOT)
    assert result.ok, [violation.format() for violation in result.violations]
    completed = run_archgate(REPO_ROOT)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "AG-01..AG-06 passed" in completed.stdout


@pytest.mark.parametrize("name", POSITIVE_FIXTURES)
def test_positive_fixture_passes(name: str, tmp_path: Path) -> None:
    root = _materialize_fixture(name, tmp_path)
    result = check_repo(root)
    assert result.ok, [violation.format() for violation in result.violations]
    completed = run_archgate(root)
    assert completed.returncode == 0, completed.stdout + completed.stderr


@pytest.mark.parametrize(("name", "rule_id"), NEGATIVE_FIXTURES)
def test_negative_fixture_is_rejected(name: str, rule_id: str, tmp_path: Path) -> None:
    root = _materialize_fixture(name, tmp_path)
    result = check_repo(root)
    assert not result.ok
    assert any(violation.rule_id == rule_id for violation in result.violations)
    completed = run_archgate(root)
    assert completed.returncode != 0
    assert rule_id in completed.stdout


_MATERIALIZED_SOURCES: dict[str, tuple[str, str]] = {
    "ag02_negative_syntax_error": ("components/alpha/api.py", "def broken(\n"),
    "ag03_negative_bad_pyproject": (
        "components/alpha/pyproject.toml",
        "[[[not valid toml\n",
    ),
    "ag02_negative_star_import": ("components/alpha/api.py", "from beta import *\n"),
    "ag02_negative_components_star": (
        "components/alpha/api.py",
        "import components.beta\nfrom components import *\n\nVALUE = beta.internal\n",
    ),
    "ag02_negative_lambda_arg": (
        "components/alpha/api.py",
        "import beta\n\nf = lambda m: m.internal\nVALUE = f(beta)\n",
    ),
    "ag02_negative_builtins_getattr": (
        "components/alpha/api.py",
        'VALUE = getattr(__builtins__, "__import__")("beta.internal")\n',
    ),
    "ag02_positive_lambda_shadow": (
        "components/alpha/api.py",
        "import beta\n\nload = lambda beta: beta.internal\n"
        'VALUE = load(type("X", (), {"internal": 1})())\n',
    ),
    "ag02_positive_local_shadow": (
        "components/alpha/api.py",
        "import beta\n\n\ndef read() -> int:\n"
        '    beta = type("X", (), {"internal": 1})()\n'
        "    return beta.internal\n\n"
        "class Holder:\n"
        '    beta = type("X", (), {"internal": 2})()\n'
        "    value = beta.internal\n",
    ),
    "ag02_negative_paren_binding": (
        "components/alpha/api.py",
        "import beta\n\nb = (beta)\nVALUE = b.internal\n",
    ),
    "ag02_negative_unpack_import": (
        "components/alpha/api.py",
        'b, = (__import__("beta"),)\nVALUE = b.internal\n',
    ),
    "ag02_negative_walrus_import": (
        "components/alpha/api.py",
        'if (b := __import__("beta")):\n    VALUE = b.internal\n',
    ),
    "ag02_negative_from_components_unpack": (
        "components/alpha/api.py",
        "from components import beta\n\nx, = (beta,)\nVALUE = x.internal\n",
    ),
    "ag02_negative_from_components_walrus": (
        "components/alpha/api.py",
        "from components import beta\n\nif (x := beta):\n    VALUE = x.internal\n",
    ),
}


def _materialize_fixture(name: str, tmp_path: Path) -> Path:
    source = FIXTURES / name
    override = _MATERIALIZED_SOURCES.get(name)
    if override is None:
        return source
    root = tmp_path / name
    shutil.copytree(source, root)
    relative, content = override
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return root


def test_ag04_select_is_not_a_write() -> None:
    result = check_repo(FIXTURES / "ag04_positive")
    assert result.ok, [violation.format() for violation in result.violations]


def test_ag06_rejects_oversized_file(tmp_path: Path) -> None:
    oversized = tmp_path / "blob.bin"
    oversized.write_bytes(b"x" * (MAX_FILE_BYTES + 1))
    result = check_repo(tmp_path)
    assert not result.ok
    assert any(violation.rule_id == "AG-06" for violation in result.violations)
    completed = run_archgate(tmp_path)
    assert completed.returncode != 0
    assert "AG-06" in completed.stdout


def test_each_rule_has_negative_fixture() -> None:
    covered = {rule_id for _, rule_id in NEGATIVE_FIXTURES}
    assert covered == {"AG-01", "AG-02", "AG-03", "AG-04", "AG-05", "AG-06"}


def test_missing_root_fails(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist"
    completed = run_archgate(missing)
    assert completed.returncode != 0
    assert "does not exist" in completed.stdout or "does not exist" in completed.stderr


def test_ag06_scans_fixture_directory(tmp_path: Path) -> None:
    fixture_root = tmp_path / "tools" / "archgate" / "fixtures"
    leak = fixture_root / "logs" / "app.log"
    leak.parent.mkdir(parents=True)
    leak.write_text("leak\n", encoding="utf-8")
    (fixture_root / "DSH_HOME").mkdir()
    (fixture_root / "DSH_HOME" / "c.json").write_text("{}\n", encoding="utf-8")
    result = check_repo(tmp_path)
    assert not result.ok
    assert any(violation.rule_id == "AG-06" for violation in result.violations)
    completed = run_archgate(tmp_path)
    assert completed.returncode != 0
    assert "AG-06" in completed.stdout


def test_ag06_does_not_skip_nested_known_negative_dir(tmp_path: Path) -> None:
    leak = (
        tmp_path
        / "tools"
        / "archgate"
        / "fixtures"
        / "ag02_positive"
        / "ag06_negative"
        / "logs"
        / "real.log"
    )
    leak.parent.mkdir(parents=True)
    leak.write_text("leak\n", encoding="utf-8")
    result = check_repo(tmp_path)
    assert not result.ok
    assert any(violation.rule_id == "AG-06" for violation in result.violations)
    completed = run_archgate(tmp_path)
    assert completed.returncode != 0
    assert "AG-06" in completed.stdout


def test_ag06_does_not_skip_unknown_negative_prefix(tmp_path: Path) -> None:
    leak = tmp_path / "tools" / "archgate" / "fixtures" / "ag06_negative_stash" / "logs"
    leak.mkdir(parents=True)
    (leak / "app.log").write_text("leak\n", encoding="utf-8")
    result = check_repo(tmp_path)
    assert not result.ok
    assert any(violation.rule_id == "AG-06" for violation in result.violations)
