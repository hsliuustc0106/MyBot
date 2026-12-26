"""Positive and negative fixtures for AG-01 through AG-06."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tools.archgate.engine import check_repo
from tools.archgate.paths import MAX_FILE_BYTES
from tools.archgate.tests.conftest import FIXTURES, REPO_ROOT, run_archgate, run_archgate_cli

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
    "ag02_positive_print_json",
    "ag02_positive_return_json",
    "ag02_positive_inspect_getfile_os",
    "ag02_positive_find_spec_json",
    "ag02_positive_shadow_sys",
    "ag02_positive_shadow_builtins",
    "ag02_positive_sys_handles",
    "ag02_positive_dunder_import_json",
    "ag02_positive_ordinary_strings",
    "ag02_positive_pkgutil_json",
    "ag02_positive_mock_patch_json",
    "ag02_positive_builtins_get_len",
    "ag02_positive_unittest_alias_json",
    "ag02_positive_self_modules_assign",
    "ag02_positive_pydoc_locate_json",
    "ag02_positive_resources_files_json",
    "ag02_positive_help_shadow",
    "ag02_positive_help_describe",
    "ag02_positive_help_usage",
    "ag02_positive_unittest_testcase",
    "ag02_positive_argparse_help",
    "ag02_positive_resources_files_own",
    "ag02_positive_logging_dictconfig_literal",
    "ag02_positive_docstring_internal",
    "ag02_positive_bare_string_internal",
    "ag02_positive_logger_internal",
    "ag02_positive_print_internal",
    "ag02_positive_valueerror_internal",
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
    ("ag02_negative_sys_alias_modules", "AG-02"),
    ("ag02_negative_passthrough_module", "AG-02"),
    ("ag02_negative_varargs_module", "AG-02"),
    ("ag02_negative_closure_module", "AG-02"),
    ("ag02_negative_builtins_subscript", "AG-02"),
    ("ag02_negative_from_builtins_exec", "AG-02"),
    ("ag02_negative_from_builtins_eval", "AG-02"),
    ("ag02_negative_builtins_alias_import", "AG-02"),
    ("ag02_negative_globals_lookup", "AG-02"),
    ("ag02_negative_locals_lookup", "AG-02"),
    ("ag02_negative_vars_noarg", "AG-02"),
    ("ag02_negative_global_assign", "AG-02"),
    ("ag02_negative_find_spec", "AG-02"),
    ("ag02_negative_find_spec_alias", "AG-02"),
    ("ag02_negative_find_spec_from", "AG-02"),
    ("ag02_negative_lazy_loader", "AG-02"),
    ("ag02_negative_machinery_find_spec", "AG-02"),
    ("ag02_negative_builtins_subscript_exec", "AG-02"),
    ("ag02_negative_builtins_get_exec", "AG-02"),
    ("ag02_negative_builtins_dict_exec", "AG-02"),
    ("ag02_negative_builtins_getattr_exec", "AG-02"),
    ("ag02_negative_builtins_vars_exec", "AG-02"),
    ("ag02_negative_os_sys_modules", "AG-02"),
    ("ag02_negative_typing_sys_modules", "AG-02"),
    ("ag02_negative_os_sys_alias", "AG-02"),
    ("ag02_negative_inspect_sys_modules", "AG-02"),
    ("ag02_negative_logging_sys_modules", "AG-02"),
    ("ag02_negative_importlib_sys_modules", "AG-02"),
    ("ag02_negative_os_sys_modules_get", "AG-02"),
    ("ag02_negative_os_sys_bind_modules", "AG-02"),
    ("ag02_negative_dunder_import_util_find_spec", "AG-02"),
    ("ag02_negative_dunder_import_importlib", "AG-02"),
    ("ag02_negative_dunder_import_sys", "AG-02"),
    ("ag02_negative_dunder_import_builtins", "AG-02"),
    ("ag02_negative_dunder_import_nonliteral", "AG-02"),
    ("ag02_negative_remember_module", "AG-02"),
    ("ag02_negative_source_file_loader", "AG-02"),
    ("ag02_negative_spec_from_file_location", "AG-02"),
    ("ag02_negative_sourceless_loader", "AG-02"),
    ("ag02_negative_extension_loader", "AG-02"),
    ("ag02_negative_spec_from_loader", "AG-02"),
    ("ag02_negative_module_from_spec", "AG-02"),
    ("ag02_negative_pathfinder_find_spec_json", "AG-02"),
    ("ag02_negative_file_finder", "AG-02"),
    ("ag02_negative_local_sys_modules_alias", "AG-02"),
    ("ag02_negative_local_sys_alias", "AG-02"),
    ("ag02_negative_local_importlib_alias", "AG-02"),
    ("ag02_negative_local_builtins_alias", "AG-02"),
    ("ag02_negative_builtins_dict_items", "AG-02"),
    ("ag02_negative_builtins_vars_items", "AG-02"),
    ("ag02_negative_dunder_builtins_dict_items", "AG-02"),
    ("ag02_negative_pkgutil_resolve_name", "AG-02"),
    ("ag02_negative_pkgutil_resolve_alias", "AG-02"),
    ("ag02_negative_pkgutil_resolve_from", "AG-02"),
    ("ag02_negative_pkgutil_get_loader", "AG-02"),
    ("ag02_negative_pkgutil_find_loader", "AG-02"),
    ("ag02_negative_pkgutil_iter_modules", "AG-02"),
    ("ag02_negative_pkgutil_walk_packages", "AG-02"),
    ("ag02_negative_pkgutil_nonliteral", "AG-02"),
    ("ag02_negative_runpy_run_module", "AG-02"),
    ("ag02_negative_runpy_run_path", "AG-02"),
    ("ag02_negative_runpy_alias", "AG-02"),
    ("ag02_negative_runpy_from", "AG-02"),
    ("ag02_negative_zipimport", "AG-02"),
    ("ag02_negative_zipimport_from", "AG-02"),
    ("ag02_negative_mock_patch", "AG-02"),
    ("ag02_negative_mock_patch_from", "AG-02"),
    ("ag02_negative_mock_patch_alias", "AG-02"),
    ("ag02_negative_mock_patch_object", "AG-02"),
    ("ag02_negative_mock_patch_dict", "AG-02"),
    ("ag02_negative_mock_patch_multiple", "AG-02"),
    ("ag02_negative_string_internal", "AG-02"),
    ("ag02_negative_string_component_path", "AG-02"),
    ("ag02_negative_string_assigned_call", "AG-02"),
    ("ag02_negative_builtins_getitem", "AG-02"),
    ("ag02_negative_builtins_alias_items", "AG-02"),
    ("ag02_negative_builtins_attr_alias", "AG-02"),
    ("ag02_negative_builtins_subscript_alias", "AG-02"),
    ("ag02_negative_pkgutil_colon", "AG-02"),
    ("ag02_negative_pkgutil_colon_private", "AG-02"),
    ("ag02_negative_sys_attr_assign", "AG-02"),
    ("ag02_negative_dunder_import_pkgutil", "AG-02"),
    ("ag02_negative_pkgutil_getattr", "AG-02"),
    ("ag02_negative_pkgutil_dunder_call", "AG-02"),
    ("ag02_negative_pkgutil_pass_module", "AG-02"),
    ("ag02_negative_unittest_alias_chain", "AG-02"),
    ("ag02_negative_builtins_get_nonliteral", "AG-02"),
    ("ag02_negative_builtins_dunder_get_exec", "AG-02"),
    ("ag02_negative_import_module_pkgutil", "AG-02"),
    ("ag02_negative_dunder_import_runpy", "AG-02"),
    ("ag02_negative_dunder_import_zipimport", "AG-02"),
    ("ag02_negative_dunder_import_unittest", "AG-02"),
    ("ag02_negative_dunder_import_mock", "AG-02"),
    ("ag02_negative_runpy_getattr", "AG-02"),
    ("ag02_negative_pkgutil_pass_func", "AG-02"),
    ("ag02_negative_print_pkgutil", "AG-02"),
    ("ag02_negative_pkgutil_attr_assign", "AG-02"),
    ("ag02_negative_string_alias_chain", "AG-02"),
    ("ag02_negative_partial_pkgutil", "AG-02"),
    ("ag02_negative_partial_run_module", "AG-02"),
    ("ag02_negative_partial_mock_patch", "AG-02"),
    ("ag02_negative_partial_locate", "AG-02"),
    ("ag02_negative_partial_help", "AG-02"),
    ("ag02_negative_partial_getattr", "AG-02"),
    ("ag02_negative_partial_eval", "AG-02"),
    ("ag02_negative_partial_dunder_import", "AG-02"),
    ("ag02_negative_methodcaller_resolve_name", "AG-02"),
    ("ag02_negative_attrgetter_resolve_name", "AG-02"),
    ("ag02_negative_methodcaller_locate", "AG-02"),
    ("ag02_negative_pydoc_locate", "AG-02"),
    ("ag02_negative_pydoc_locate_literal", "AG-02"),
    ("ag02_negative_pydoc_safeimport", "AG-02"),
    ("ag02_negative_pydoc_resolve", "AG-02"),
    ("ag02_negative_pydoc_render_doc", "AG-02"),
    ("ag02_negative_pydoc_alias", "AG-02"),
    ("ag02_negative_pydoc_from", "AG-02"),
    ("ag02_negative_pydoc_getattr", "AG-02"),
    ("ag02_negative_pydoc_dunder_call", "AG-02"),
    ("ag02_negative_dunder_import_pydoc", "AG-02"),
    ("ag02_negative_import_module_pydoc", "AG-02"),
    ("ag02_negative_resources_files", "AG-02"),
    ("ag02_negative_resources_files_literal", "AG-02"),
    ("ag02_negative_resources_path", "AG-02"),
    ("ag02_negative_resources_read_text", "AG-02"),
    ("ag02_negative_resources_read_binary", "AG-02"),
    ("ag02_negative_resources_contents", "AG-02"),
    ("ag02_negative_resources_open_text", "AG-02"),
    ("ag02_negative_resources_open_binary", "AG-02"),
    ("ag02_negative_resources_is_resource", "AG-02"),
    ("ag02_negative_resources_as_file", "AG-02"),
    ("ag02_negative_resources_from", "AG-02"),
    ("ag02_negative_resources_alias", "AG-02"),
    ("ag02_negative_pickle_loads", "AG-02"),
    ("ag02_negative_pickle_load", "AG-02"),
    ("ag02_negative_pickle_unpickler", "AG-02"),
    ("ag02_negative_pickle_alias", "AG-02"),
    ("ag02_negative_dunder_import_pickle", "AG-02"),
    ("ag02_negative_pickle_c_loads", "AG-02"),
    ("ag02_negative_pickle_from_unpickler", "AG-02"),
    ("ag02_negative_logging_dictconfig", "AG-02"),
    ("ag02_negative_logging_fileconfig", "AG-02"),
    ("ag02_negative_logging_listen", "AG-02"),
    ("ag02_negative_logging_config_alias", "AG-02"),
    ("ag02_negative_logging_config_from", "AG-02"),
    ("ag02_negative_help_concat", "AG-02"),
    ("ag02_negative_help_default", "AG-02"),
    ("ag02_negative_help_lambda_default", "AG-02"),
    ("ag02_negative_help_assign_help", "AG-02"),
    ("ag02_negative_help_comprehension", "AG-02"),
    ("ag02_negative_help_literal", "AG-02"),
    ("ag02_negative_builtins_get_help", "AG-02"),
    ("ag02_negative_builtins_subscript_help", "AG-02"),
    ("ag02_negative_builtins_getattr_help", "AG-02"),
    ("ag02_negative_pkgutil_dict_resolve", "AG-02"),
    ("ag02_negative_pydoc_dict_locate", "AG-02"),
    ("ag02_negative_pydoc_doc", "AG-02"),
    ("ag02_negative_unittest_default_loader", "AG-02"),
    ("ag02_negative_unittest_testloader", "AG-02"),
    ("ag02_negative_pkgutil_get_data", "AG-02"),
    ("ag02_negative_vars_pkgutil_dict", "AG-02"),
    ("ag02_negative_logging_dictconfig_dynamic", "AG-02"),
    ("ag02_negative_resources_files_cross", "AG-02"),
    ("ag02_negative_from_pydoc_doc", "AG-02"),
    ("ag02_negative_from_unittest_default_loader", "AG-02"),
    ("ag02_negative_from_unittest_loader_testloader", "AG-02"),
    ("ag02_negative_from_pkgutil_get_data", "AG-02"),
    ("ag02_negative_from_logging_dictconfigurator", "AG-02"),
    ("ag02_negative_from_pydoc_star", "AG-02"),
    ("ag02_negative_logging_dictconfig_ext", "AG-02"),
    ("ag02_negative_pydoc_locate_globals", "AG-02"),
    ("ag02_negative_resolve_name_globals", "AG-02"),
    ("ag02_negative_import_module_globals", "AG-02"),
    ("ag02_negative_import_unittest_loader", "AG-02"),
    ("ag02_negative_import_unittest_loader_as", "AG-02"),
    ("ag02_negative_from_importlib_bootstrap", "AG-02"),
    ("ag02_negative_import_importlib_bootstrap", "AG-02"),
    ("ag02_negative_patch_multiple_alias", "AG-02"),
    ("ag02_negative_patch_dict_alias", "AG-02"),
    ("ag02_negative_patch_stopall_globals", "AG-02"),
    ("ag02_negative_local_func_globals", "AG-02"),
    ("ag02_negative_importlib_bootstrap_attr", "AG-02"),
    ("ag02_negative_importlib_bootstrap_alias_attr", "AG-02"),
    ("ag02_negative_importlib_dict_bootstrap", "AG-02"),
    ("ag02_negative_getattr_globals", "AG-02"),
    ("ag02_negative_attrgetter_dotted_globals", "AG-02"),
    ("ag02_negative_attrgetter_multi_globals", "AG-02"),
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
    completed = run_archgate_cli(REPO_ROOT)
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


def _fixture_sources(root: Path) -> tuple[Path, ...]:
    return tuple(sorted(path for path in root.rglob("*.fixture") if path.is_file()))


def _materialize_fixture(name: str, tmp_path: Path) -> Path:
    source = FIXTURES / name
    fixture_files = _fixture_sources(source)
    if not fixture_files:
        return source
    root = tmp_path / name
    shutil.copytree(source, root)
    for fixture_file in fixture_files:
        relative = fixture_file.relative_to(source)
        target = root / relative.with_suffix("")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(fixture_file.read_text(encoding="utf-8"), encoding="utf-8")
    return root


def _negative_fixture_dirs() -> tuple[Path, ...]:
    return tuple(
        sorted(
            path
            for path in FIXTURES.iterdir()
            if path.is_dir() and path.name.startswith("ag") and "_negative" in path.name
        )
    )


def _rule_id_for_fixture(name: str) -> str:
    prefix = name.split("_", maxsplit=1)[0]
    return f"AG-{prefix[2:]}"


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
    completed = run_archgate_cli(missing)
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


def test_component_module_escape_reports_once(tmp_path: Path) -> None:
    for name in ("ag02_negative_passthrough_module", "ag02_negative_remember_module"):
        root = _materialize_fixture(name, tmp_path)
        completed = run_archgate(root)
        assert completed.returncode != 0, name
        assert completed.stdout.count("组件模块对象作为值流出") == 1, completed.stdout
        assert "AG-03" not in completed.stdout


def test_every_negative_fixture_dir_is_rejected(tmp_path: Path) -> None:
    dirs = _negative_fixture_dirs()
    assert dirs
    for fixture_dir in dirs:
        rule_id = _rule_id_for_fixture(fixture_dir.name)
        root = _materialize_fixture(fixture_dir.name, tmp_path)
        result = check_repo(root)
        assert not result.ok, fixture_dir.name
        assert any(violation.rule_id == rule_id for violation in result.violations), (
            fixture_dir.name
        )
        completed = run_archgate(root)
        assert completed.returncode != 0, fixture_dir.name
        assert rule_id in completed.stdout, fixture_dir.name


def test_negative_fixture_dirs_commit_violation_source() -> None:
    missing: list[str] = []
    for fixture_dir in _negative_fixture_dirs():
        fixture_files = _fixture_sources(fixture_dir)
        if fixture_files:
            empty = [path.name for path in fixture_files if not path.read_text(encoding="utf-8")]
            if empty:
                missing.append(f"{fixture_dir.name}: empty {', '.join(empty)}")
            continue
        result = check_repo(fixture_dir)
        if result.ok:
            missing.append(fixture_dir.name)
    assert missing == []
