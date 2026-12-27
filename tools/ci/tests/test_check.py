"""CLI coverage for the single-command L0 runner."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest
from pytest import CaptureFixture
from tools.ci.check import full_steps, l0_steps, main, run_l0, run_verify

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


def test_check_profile_fast_runs_l0_steps(tmp_path: Path, capsys: CaptureFixture[str]) -> None:
    calls: list[tuple[str, ...]] = []

    def runner(command: Sequence[str], cwd: Path) -> int:
        calls.append(tuple(command))
        assert cwd == tmp_path
        return 0

    log_dir = tmp_path / "logs"
    code = run_verify(
        tmp_path,
        profile="fast",
        skip_pytest=True,
        log_dir=log_dir,
        runner=runner,
        sha_reader=lambda _root: "unknown",
    )
    captured = capsys.readouterr()
    expected = [command for _name, command in l0_steps(skip_pytest=True)]
    assert code == 0
    assert calls == expected
    assert "profile: fast" in captured.out
    assert "result: PASS" in captured.out
    assert "L0 通过" in captured.out


def test_check_profile_fast_default_includes_lane_l0(
    tmp_path: Path,
    capsys: CaptureFixture[str],
) -> None:
    calls: list[str] = []

    def runner(command: Sequence[str], cwd: Path) -> int:
        calls.append(" ".join(command))
        return 0

    code = run_verify(
        tmp_path,
        profile="fast",
        skip_pytest=False,
        log_dir=tmp_path / "logs",
        runner=runner,
        sha_reader=lambda _root: "unknown",
    )
    captured = capsys.readouterr()
    assert code == 0
    assert any(item.endswith("tools.ci.lane run --lane L0") for item in calls)
    assert "lane run L0: PASS" in captured.out


def test_check_profile_full_runs_existing_commands(
    tmp_path: Path,
    capsys: CaptureFixture[str],
) -> None:
    calls: list[tuple[tuple[str, ...], Path]] = []

    def runner(command: Sequence[str], cwd: Path) -> int:
        calls.append((tuple(command), cwd))
        return 0

    code = run_verify(
        tmp_path,
        profile="full",
        log_dir=tmp_path / "logs",
        runner=runner,
        sha_reader=lambda _root: "a" * 40,
    )
    captured = capsys.readouterr()
    commands = [command for command, _cwd in calls]
    assert code == 0
    assert [step.name for step in full_steps(tmp_path, skip_pytest=False)] == [
        "L0",
        "L1",
        "L2",
        "web ui build",
        "playwright",
    ]
    assert (_lane_command("L1"), tmp_path) in calls
    assert (_lane_command("L2"), tmp_path) in calls
    assert (("npm", "run", "build"), tmp_path / "components/web_ui") in calls
    assert (("npx", "playwright", "test"), tmp_path / "testing/web_ui") in calls
    assert all("live-smoke" not in " ".join(command) for command in commands)
    assert all("DEEPSEEK_API_KEY" not in " ".join(command) for command in commands)
    assert "L0: PASS" in captured.out
    assert "L1: PASS" in captured.out
    assert "L2: PASS" in captured.out
    assert "web ui build: PASS" in captured.out
    assert "playwright: PASS" in captured.out
    assert "head: " + ("a" * 40) in captured.out
    assert "profile: full" in captured.out
    assert "total:" in captured.out
    assert "result: PASS" in captured.out
    assert "full 通过" in captured.out


def test_check_summary_reports_repo_sha(tmp_path: Path, capsys: CaptureFixture[str]) -> None:
    def runner(command: Sequence[str], cwd: Path) -> int:
        return 0

    code = run_verify(
        REPO_ROOT,
        profile="fast",
        skip_pytest=True,
        log_dir=tmp_path / "logs",
        runner=runner,
    )
    captured = capsys.readouterr()
    sha = subprocess.check_output(
        ["git", "rev-parse", "HEAD"],
        cwd=REPO_ROOT,
        text=True,
    ).strip()
    assert code == 0
    assert len(sha) == 40
    assert f"head: {sha}" in captured.out


def test_check_summary_uses_sha_fallback_outside_git(
    tmp_path: Path,
    capsys: CaptureFixture[str],
) -> None:
    def runner(command: Sequence[str], cwd: Path) -> int:
        return 0

    code = run_verify(
        tmp_path,
        profile="fast",
        skip_pytest=True,
        log_dir=tmp_path / "logs",
        runner=runner,
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "head: unknown" in captured.out


def test_check_failed_step_reports_log_path(
    tmp_path: Path,
    capsys: CaptureFixture[str],
) -> None:
    def runner(command: Sequence[str], cwd: Path) -> int:
        rendered = " ".join(command)
        if rendered.endswith("playwright test"):
            return 7
        return 0

    log_dir = tmp_path / "logs"
    code = run_verify(
        tmp_path,
        profile="full",
        log_dir=log_dir,
        runner=runner,
        sha_reader=lambda _root: "unknown",
    )
    captured = capsys.readouterr()
    log_path = log_dir / "05-playwright.log"
    assert code == 1
    assert log_path.is_file()
    assert "exit: 7" in log_path.read_text(encoding="utf-8")
    assert "playwright: FAIL" in captured.out
    assert f"log={log_path}" in captured.out
    assert "result: FAIL" in captured.out
    assert "full 失败" in captured.out
    assert "s" in captured.out
    assert not (tmp_path / "05-playwright.log").exists()


def test_check_log_dir_rejects_repo_root(tmp_path: Path, capsys: CaptureFixture[str]) -> None:
    code = run_verify(tmp_path, profile="fast", skip_pytest=True, log_dir=tmp_path)
    captured = capsys.readouterr()
    assert code == 1
    assert "--log-dir 不得指向仓库根" in captured.err


def test_check_main_accepts_profile_full_for_missing_root() -> None:
    missing = REPO_ROOT / "does-not-exist-check-root"
    assert main(["--root", str(missing), "--profile", "full"]) == 1


def _lane_command(lane: str) -> tuple[str, ...]:
    return (sys.executable, "-m", "tools.ci.lane", "run", "--lane", lane)
