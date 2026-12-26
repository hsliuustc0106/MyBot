"""CLI coverage for the single-command L0 runner."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest
from pytest import CaptureFixture
from tools.ci.check import l0_steps, main, run_l0

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_l0_steps_default_include_full_gate() -> None:
    names = [name for name, _command in l0_steps(skip_pytest=False)]
    assert names == [
        "ruff check",
        "ruff format",
        "pyright",
        "comment ban",
        "md guard",
        "import guard",
        "archgate",
        "lane validate",
        "lane run L0",
    ]


def test_l0_steps_skip_pytest_omits_lane_run() -> None:
    names = [name for name, _command in l0_steps(skip_pytest=True)]
    assert "lane run L0" not in names
    assert names[-1] == "lane validate"


def test_check_fail_fast_stops_after_first_failure(
    tmp_path: Path,
    capsys: CaptureFixture[str],
) -> None:
    calls: list[str] = []

    def runner(command: Sequence[str], cwd: Path) -> int:
        rendered = " ".join(command)
        calls.append(rendered)
        if rendered == "ruff check .":
            return 1
        return 0

    code = run_l0(tmp_path, skip_pytest=True, runner=runner)
    captured = capsys.readouterr()
    assert code == 1
    assert len(calls) == 1
    assert "ruff check" in captured.out
    assert "L0 失败" in captured.out


def test_check_keep_going_reports_summary(tmp_path: Path, capsys: CaptureFixture[str]) -> None:
    def runner(command: Sequence[str], cwd: Path) -> int:
        rendered = " ".join(command)
        if rendered.endswith("pyright") or rendered == "pyright":
            return 2
        return 0

    code = run_l0(tmp_path, skip_pytest=True, keep_going=True, runner=runner)
    captured = capsys.readouterr()
    assert code == 1
    assert "pyright 失败" in captured.out
    assert "L0 失败：pyright" in captured.out


def test_check_success_with_stub_runner(tmp_path: Path, capsys: CaptureFixture[str]) -> None:
    def runner(command: Sequence[str], cwd: Path) -> int:
        return 0

    code = run_l0(tmp_path, skip_pytest=True, runner=runner)
    captured = capsys.readouterr()
    assert code == 0
    assert "L0 通过" in captured.out


def test_check_missing_root_fails() -> None:
    missing = REPO_ROOT / "does-not-exist-check-root"
    assert main(["--root", str(missing), "--skip-pytest"]) == 1


def test_check_help_exits_zero() -> None:
    with pytest.raises(SystemExit) as raised:
        main(["--help"])
    assert raised.value.code == 0
