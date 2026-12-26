"""Positive and negative coverage for the case registry validator."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import cast

from tools.ci.registry import (
    catalog_path,
    discover_case_files,
    load_schema,
    validate_registry,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
TODAY = dt.date(2026, 12, 25)

_VALID_CASE = """\
schema_version: 1
cases:
  - id: sample-ok
    path: tools/ci/tests/test_ok.py
    lane: L0
    status: active
    participants:
      real: []
"""


def test_schema_requires_documented_fields() -> None:
    schema = load_schema(REPO_ROOT)
    assert schema.get("required") == ["schema_version", "cases"]
    defs = schema.get("$defs")
    assert isinstance(defs, dict)
    typed_defs = cast(dict[str, object], defs)
    case = typed_defs.get("case")
    assert isinstance(case, dict)
    typed_case = cast(dict[str, object], case)
    assert typed_case.get("required") == ["id", "path", "lane", "status", "participants"]
    assert typed_case.get("additionalProperties") is False


def test_repo_registry_is_valid() -> None:
    result = validate_registry(REPO_ROOT)
    assert result.errors == ()
    assert result.ok
    assert result.registry is not None
    disk = set(discover_case_files(REPO_ROOT))
    registered = {case.path for case in result.registry.cases}
    assert disk == registered
    assert catalog_path(REPO_ROOT).is_file()


def test_valid_mini_repo_passes(tmp_path: Path) -> None:
    root = _mini_repo(tmp_path, _VALID_CASE)
    result = validate_registry(root, today=TODAY)
    assert result.errors == ()
    assert result.ok


def test_unregistered_test_file_fails(tmp_path: Path) -> None:
    root = _mini_repo(tmp_path, _VALID_CASE)
    extra = root / "tools" / "ci" / "tests" / "test_unregistered.py"
    extra.write_text("def test_extra() -> None:\n    assert True\n", encoding="utf-8")
    result = validate_registry(root, today=TODAY)
    assert not result.ok
    assert any(
        "未注册的用例文件" in error and "test_unregistered.py" in error for error in result.errors
    )


def test_missing_referenced_file_fails(tmp_path: Path) -> None:
    catalog = """\
schema_version: 1
cases:
  - id: missing-file
    path: tools/ci/tests/test_missing.py
    lane: L0
    status: active
    participants:
      real: []
"""
    root = _mini_repo(tmp_path, catalog, write_test=False)
    result = validate_registry(root, today=TODAY)
    assert not result.ok
    assert any("用例文件不存在" in error and "test_missing.py" in error for error in result.errors)


def test_quarantined_missing_expires_fails(tmp_path: Path) -> None:
    catalog = """\
schema_version: 1
cases:
  - id: quarantined-no-expires
    path: tools/ci/tests/test_ok.py
    lane: L0
    status: quarantined
    participants:
      real: []
    quarantine:
      issue: "#2"
"""
    root = _mini_repo(tmp_path, catalog)
    result = validate_registry(root, today=TODAY)
    assert not result.ok
    joined = "\n".join(result.errors)
    assert "expires" in joined or "到期日" in joined


def test_quarantined_missing_issue_fails(tmp_path: Path) -> None:
    catalog = """\
schema_version: 1
cases:
  - id: quarantined-no-issue
    path: tools/ci/tests/test_ok.py
    lane: L0
    status: quarantined
    participants:
      real: []
    quarantine:
      expires: "2027-06-30"
"""
    root = _mini_repo(tmp_path, catalog)
    result = validate_registry(root, today=TODAY)
    assert not result.ok
    joined = "\n".join(result.errors)
    assert "issue" in joined or "关联 issue" in joined


def test_quarantined_missing_block_fails(tmp_path: Path) -> None:
    catalog = """\
schema_version: 1
cases:
  - id: quarantined-no-block
    path: tools/ci/tests/test_ok.py
    lane: L0
    status: quarantined
    participants:
      real: []
"""
    root = _mini_repo(tmp_path, catalog)
    result = validate_registry(root, today=TODAY)
    assert not result.ok
    joined = "\n".join(result.errors)
    assert "quarantine" in joined or "到期日" in joined


def test_quarantined_invalid_date_fails(tmp_path: Path) -> None:
    catalog = """\
schema_version: 1
cases:
  - id: quarantined-bad-date
    path: tools/ci/tests/test_ok.py
    lane: L0
    status: quarantined
    participants:
      real: []
    quarantine:
      issue: "#2"
      expires: "2026-13-40"
"""
    root = _mini_repo(tmp_path, catalog)
    result = validate_registry(root, today=TODAY)
    assert not result.ok
    joined = "\n".join(result.errors)
    assert "到期日" in joined or "expires" in joined


def test_quarantined_expired_date_fails(tmp_path: Path) -> None:
    catalog = """\
schema_version: 1
cases:
  - id: quarantined-expired
    path: tools/ci/tests/test_ok.py
    lane: L0
    status: quarantined
    participants:
      real: []
    quarantine:
      issue: "#2"
      expires: "2026-12-24"
"""
    root = _mini_repo(tmp_path, catalog)
    result = validate_registry(root, today=TODAY)
    assert not result.ok
    assert any("隔离已到期" in error for error in result.errors)


def test_quarantined_valid_entry_passes(tmp_path: Path) -> None:
    catalog = """\
schema_version: 1
cases:
  - id: quarantined-ok
    path: tools/ci/tests/test_ok.py
    lane: L1
    status: quarantined
    participants:
      real: []
    quarantine:
      issue: "#2"
      expires: "2027-06-30"
"""
    root = _mini_repo(tmp_path, catalog)
    result = validate_registry(root, today=TODAY)
    assert result.errors == ()
    assert result.ok


def test_l2_empty_real_participants_fails(tmp_path: Path) -> None:
    catalog = """\
schema_version: 1
cases:
  - id: l2-empty-real
    path: tools/ci/tests/test_ok.py
    lane: L2
    status: active
    participants:
      real: []
"""
    root = _mini_repo(tmp_path, catalog)
    result = validate_registry(root, today=TODAY)
    assert not result.ok
    assert any("participants.real" in error for error in result.errors)


def test_l3_empty_real_participants_fails(tmp_path: Path) -> None:
    catalog = """\
schema_version: 1
cases:
  - id: l3-empty-real
    path: tools/ci/tests/test_ok.py
    lane: L3
    status: active
    participants:
      real: []
"""
    root = _mini_repo(tmp_path, catalog)
    result = validate_registry(root, today=TODAY)
    assert not result.ok
    assert any("participants.real" in error for error in result.errors)


def test_l2_with_real_participants_passes(tmp_path: Path) -> None:
    catalog = """\
schema_version: 1
cases:
  - id: l2-ok
    path: tools/ci/tests/test_ok.py
    lane: L2
    status: active
    participants:
      real: ["dsh"]
"""
    root = _mini_repo(tmp_path, catalog)
    result = validate_registry(root, today=TODAY)
    assert result.errors == ()
    assert result.ok


def test_unknown_field_fails(tmp_path: Path) -> None:
    catalog = """\
schema_version: 1
cases:
  - id: extra-field
    path: tools/ci/tests/test_ok.py
    lane: L0
    status: active
    participants:
      real: []
    extra: nope
"""
    root = _mini_repo(tmp_path, catalog)
    result = validate_registry(root, today=TODAY)
    assert not result.ok
    assert any("extra" in error for error in result.errors)


def test_missing_catalog_fails(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    result = validate_registry(root, today=TODAY)
    assert not result.ok
    assert any("缺少用例注册表" in error for error in result.errors)


def test_whitespace_only_real_participant_fails(tmp_path: Path) -> None:
    catalog = """\
schema_version: 1
cases:
  - id: l2-blank-real
    path: tools/ci/tests/test_ok.py
    lane: L2
    status: active
    participants:
      real: ["   "]
"""
    root = _mini_repo(tmp_path, catalog)
    result = validate_registry(root, today=TODAY)
    assert not result.ok
    joined = "\n".join(result.errors)
    assert "participants.real" in joined or "空白" in joined or "\\S" in joined


def test_malformed_component_toml_fails(tmp_path: Path) -> None:
    root = _mini_repo(tmp_path, _VALID_CASE)
    component = root / "components" / "demo"
    component.mkdir(parents=True)
    (component / "component.toml").write_text("[[[not toml", encoding="utf-8")
    result = validate_registry(root, today=TODAY)
    assert not result.ok
    assert any("component.toml" in error and "无法解析" in error for error in result.errors)


def test_symlink_escaping_repo_root_fails(tmp_path: Path) -> None:
    root = _mini_repo(tmp_path, _VALID_CASE)
    outside = tmp_path / "outside_test.py"
    outside.write_text("def test_outside() -> None:\n    assert True\n", encoding="utf-8")
    link = root / "tools" / "ci" / "tests" / "test_escape.py"
    link.symlink_to(outside)
    result = validate_registry(root, today=TODAY)
    assert not result.ok
    assert any("逃出仓库根" in error for error in result.errors)


def _mini_repo(tmp_path: Path, catalog: str, *, write_test: bool = True) -> Path:
    root = tmp_path / "repo"
    catalog_dir = root / "testing" / "catalog"
    tests_dir = root / "tools" / "ci" / "tests"
    catalog_dir.mkdir(parents=True)
    tests_dir.mkdir(parents=True)
    schema_src = REPO_ROOT / "testing" / "catalog" / "cases.schema.json"
    (catalog_dir / "cases.schema.json").write_text(
        schema_src.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (catalog_dir / "cases.yaml").write_text(catalog, encoding="utf-8")
    if write_test:
        (tests_dir / "test_ok.py").write_text(
            "def test_ok() -> None:\n    assert True\n",
            encoding="utf-8",
        )
    return root
