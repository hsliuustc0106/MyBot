"""CLI coverage for tools.ci.lane."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from pytest import CaptureFixture
from tools.ci.lane import main

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_lane_validate_passes_on_repo() -> None:
    assert main(["--root", str(REPO_ROOT), "validate"]) == 0


def test_lane_list_l0_includes_current_repo_tests(capsys: CaptureFixture[str]) -> None:
    code = main(["--root", str(REPO_ROOT), "list", "--lane", "L0"])
    captured = capsys.readouterr()
    assert code == 0
    output = captured.out
    assert "tools/ci/tests/test_repo_skeleton.py" in output
    assert "tools/ci/tests/test_registry.py" in output
    assert "tools/archgate/tests/test_archgate.py" in output
    assert "tools/archgate/tests/test_archgate_ext.py" in output
    assert "L1\t" not in output


def test_lane_validate_cli_module_exits_zero() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "tools.ci.lane", "validate"],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "注册表校验通过" in completed.stdout


def test_lane_script_validate_exits_zero() -> None:
    completed = subprocess.run(
        [sys.executable, "tools/ci/lane.py", "validate"],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


def test_lane_run_l0_on_mini_repo(tmp_path: Path) -> None:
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
    (catalog_dir / "cases.yaml").write_text(
        """\
schema_version: 1
cases:
  - id: mini-l0
    path: tools/ci/tests/test_ok.py
    lane: L0
    status: active
    participants:
      real: []
""",
        encoding="utf-8",
    )
    (tests_dir / "test_ok.py").write_text(
        "def test_ok() -> None:\n    assert True\n",
        encoding="utf-8",
    )
    (root / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\naddopts = ["-q"]\npythonpath = ["."]\n',
        encoding="utf-8",
    )
    code = main(["--root", str(root), "run", "--lane", "L0"])
    assert code == 0


def test_lane_unregistered_file_exits_nonzero(tmp_path: Path) -> None:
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
    (catalog_dir / "cases.yaml").write_text(
        """\
schema_version: 1
cases:
  - id: mini-l0
    path: tools/ci/tests/test_ok.py
    lane: L0
    status: active
    participants:
      real: []
""",
        encoding="utf-8",
    )
    (tests_dir / "test_ok.py").write_text(
        "def test_ok() -> None:\n    assert True\n",
        encoding="utf-8",
    )
    (tests_dir / "test_unregistered.py").write_text(
        "def test_extra() -> None:\n    assert True\n",
        encoding="utf-8",
    )
    completed = subprocess.run(
        [sys.executable, "-m", "tools.ci.lane", "--root", str(root), "validate"],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode != 0
    assert "未注册的用例文件" in completed.stderr


def test_lane_missing_root_fails() -> None:
    missing = REPO_ROOT / "does-not-exist-lane-root"
    assert main(["--root", str(missing), "validate"]) == 1


def test_lane_unsupported_runner_fails_closed(tmp_path: Path, capsys: CaptureFixture[str]) -> None:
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
    (catalog_dir / "cases.yaml").write_text(
        """\
schema_version: 1
cases:
  - id: mini-ts
    path: tools/ci/tests/widget.test.ts
    lane: L0
    status: active
    participants:
      real: []
""",
        encoding="utf-8",
    )
    (tests_dir / "widget.test.ts").write_text("export {};\n", encoding="utf-8")
    code = main(["--root", str(root), "run", "--lane", "L0"])
    captured = capsys.readouterr()
    assert code != 0
    assert "不受支持的用例运行器" in captured.err
    assert "widget.test.ts" in captured.err
