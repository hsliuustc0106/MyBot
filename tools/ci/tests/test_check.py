"""CLI coverage for the single-command L0 runner."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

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
    root, log_dir = _repo_and_logs(tmp_path)
    calls: list[tuple[str, ...]] = []

    def runner(command: Sequence[str], cwd: Path) -> int:
        calls.append(tuple(command))
        assert cwd == root
        return 0

    code = run_verify(
        root,
        profile="fast",
        skip_pytest=True,
        log_dir=log_dir,
        runner=runner,
        sha_reader=lambda _root: "unknown",
    )
    captured = capsys.readouterr()
    expected = [command for _name, command in l0_steps(skip_pytest=True)]
    summary = _summary(captured.out)
    assert code == 0
    assert calls == expected
    assert summary["profile"] == "fast"
    assert summary["passed"] is True
    assert "L0 通过" in captured.out


def test_check_profile_fast_default_includes_lane_l0(
    tmp_path: Path,
    capsys: CaptureFixture[str],
) -> None:
    root, log_dir = _repo_and_logs(tmp_path)
    calls: list[str] = []

    def runner(command: Sequence[str], cwd: Path) -> int:
        calls.append(" ".join(command))
        return 0

    code = run_verify(
        root,
        profile="fast",
        skip_pytest=False,
        log_dir=log_dir,
        runner=runner,
        sha_reader=lambda _root: "unknown",
    )
    captured = capsys.readouterr()
    summary = _summary(captured.out)
    names = [str(step["name"]) for step in _steps(summary)]
    assert code == 0
    assert any(item.endswith("tools.ci.lane run --lane L0") for item in calls)
    assert "lane run L0" in names


def test_check_profile_full_runs_existing_commands(
    tmp_path: Path,
    capsys: CaptureFixture[str],
) -> None:
    root, log_dir = _repo_and_logs(tmp_path)
    calls: list[tuple[tuple[str, ...], Path]] = []

    def runner(command: Sequence[str], cwd: Path) -> int:
        calls.append((tuple(command), cwd))
        return 0

    code = run_verify(
        root,
        profile="full",
        log_dir=log_dir,
        runner=runner,
        sha_reader=lambda _root: "a" * 40,
    )
    captured = capsys.readouterr()
    commands = [command for command, _cwd in calls]
    summary = _summary(captured.out)
    assert code == 0
    assert [step.name for step in full_steps(root, skip_pytest=False)] == [
        "L0",
        "L1",
        "L2",
        "web ui build",
        "playwright",
        "repo guard",
    ]
    assert (_lane_command("L1"), root) in calls
    assert (_lane_command("L2"), root) in calls
    assert (("npm", "ci"), root / "components/web_ui") in calls
    assert (("npm", "run", "build"), root / "components/web_ui") in calls
    assert (("npm", "ci"), root / "testing/web_ui") in calls
    assert (("npx", "playwright", "test"), root / "testing/web_ui") in calls
    assert (_repo_guard_command(), root) in calls
    assert all("live-smoke" not in " ".join(command) for command in commands)
    assert all("DEEPSEEK_API_KEY" not in " ".join(command) for command in commands)
    assert summary["head_sha"] == "a" * 40
    assert summary["profile"] == "full"
    assert summary["passed"] is True
    playwright = _step_named(summary, "playwright")
    assert playwright["artifact_path"] == "tmp/playwright"
    assert "full 通过" in captured.out


def test_check_profile_full_fail_fast_stops_after_first_failure(
    tmp_path: Path,
    capsys: CaptureFixture[str],
) -> None:
    root, log_dir = _repo_and_logs(tmp_path)
    calls: list[str] = []

    def runner(command: Sequence[str], cwd: Path) -> int:
        rendered = " ".join(command)
        calls.append(rendered)
        if rendered.endswith("tools.ci.lane run --lane L1"):
            return 3
        return 0

    code = run_verify(
        root,
        profile="full",
        log_dir=log_dir,
        runner=runner,
        sha_reader=lambda _root: "unknown",
    )
    captured = capsys.readouterr()
    summary = _summary(captured.out)
    steps = _steps(summary)
    names = [str(step["name"]) for step in steps]
    assert code == 1
    assert names == ["L0", "L1"]
    assert not any(item.endswith("tools.ci.lane run --lane L2") for item in calls)
    assert summary["passed"] is False
    assert steps[1]["exit_code"] == 3


def test_check_profile_full_keep_going_runs_remaining_steps(
    tmp_path: Path,
    capsys: CaptureFixture[str],
) -> None:
    root, log_dir = _repo_and_logs(tmp_path)
    calls: list[str] = []

    def runner(command: Sequence[str], cwd: Path) -> int:
        rendered = " ".join(command)
        calls.append(rendered)
        if rendered.endswith("tools.ci.lane run --lane L1"):
            return 3
        return 0

    code = run_verify(
        root,
        profile="full",
        keep_going=True,
        log_dir=log_dir,
        runner=runner,
        sha_reader=lambda _root: "unknown",
    )
    captured = capsys.readouterr()
    summary = _summary(captured.out)
    steps = _steps(summary)
    names = [str(step["name"]) for step in steps]
    assert code == 1
    assert names == ["L0", "L1", "L2", "web ui build", "playwright", "repo guard"]
    assert any(item.endswith("tools.ci.lane run --lane L2") for item in calls)
    assert summary["passed"] is False
    assert steps[1]["exit_code"] == 3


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
    summary = _summary(captured.out)
    assert code == 0
    assert len(sha) == 40
    assert summary["head_sha"] == sha
    for step in _steps(summary):
        assert "name" in step
        assert "exit_code" in step
        assert "duration_s" in step
        assert "log_path" in step
        assert isinstance(step["duration_s"], int | float)


def test_check_summary_uses_sha_fallback_outside_git(
    tmp_path: Path,
    capsys: CaptureFixture[str],
) -> None:
    root, log_dir = _repo_and_logs(tmp_path)

    def runner(command: Sequence[str], cwd: Path) -> int:
        return 0

    code = run_verify(
        root,
        profile="fast",
        skip_pytest=True,
        log_dir=log_dir,
        runner=runner,
    )
    captured = capsys.readouterr()
    summary = _summary(captured.out)
    assert code == 0
    assert summary["head_sha"] == "unknown"


def test_check_failed_step_reports_log_path(
    tmp_path: Path,
    capsys: CaptureFixture[str],
) -> None:
    root, log_dir = _repo_and_logs(tmp_path)

    def runner(command: Sequence[str], cwd: Path) -> int:
        rendered = " ".join(command)
        if rendered.endswith("playwright test"):
            return 7
        return 0

    code = run_verify(
        root,
        profile="full",
        log_dir=log_dir,
        runner=runner,
        sha_reader=lambda _root: "unknown",
    )
    captured = capsys.readouterr()
    summary = _summary(captured.out)
    playwright = _step_named(summary, "playwright")
    log_path = Path(str(playwright["log_path"]))
    assert code == 1
    assert log_path.is_file()
    assert "exit: 7" in log_path.read_text(encoding="utf-8")
    assert playwright["exit_code"] == 7
    assert playwright["artifact_path"] == "tmp/playwright"
    assert summary["passed"] is False
    assert "full 失败" in captured.out
    assert not (root / "05-playwright.log").exists()


def test_check_log_dir_rejects_repo_root(tmp_path: Path, capsys: CaptureFixture[str]) -> None:
    root, _log_dir = _repo_and_logs(tmp_path)
    code = run_verify(root, profile="fast", skip_pytest=True, log_dir=root)
    captured = capsys.readouterr()
    assert code == 1
    assert "--log-dir 不得位于仓库根之内" in captured.err


def test_check_log_dir_rejects_subdirectory_inside_repo(
    tmp_path: Path,
    capsys: CaptureFixture[str],
) -> None:
    root, _log_dir = _repo_and_logs(tmp_path)
    code = run_verify(root, profile="fast", skip_pytest=True, log_dir=root / "logs")
    captured = capsys.readouterr()
    assert code == 1
    assert "--log-dir 不得位于仓库根之内" in captured.err


def test_check_default_temp_log_dir_removed_on_success(
    tmp_path: Path,
    capsys: CaptureFixture[str],
) -> None:
    root, _log_dir = _repo_and_logs(tmp_path)

    def runner(command: Sequence[str], cwd: Path) -> int:
        return 0

    code = run_verify(
        root,
        profile="fast",
        skip_pytest=True,
        runner=runner,
        sha_reader=lambda _root: "unknown",
    )
    captured = capsys.readouterr()
    summary = _summary(captured.out)
    log_path = Path(str(_steps(summary)[0]["log_path"]))
    assert code == 0
    assert summary["passed"] is True
    assert not log_path.exists()
    assert not log_path.parent.exists()


def test_check_default_temp_log_dir_kept_on_failure(
    tmp_path: Path,
    capsys: CaptureFixture[str],
) -> None:
    root, _log_dir = _repo_and_logs(tmp_path)

    def runner(command: Sequence[str], cwd: Path) -> int:
        rendered = " ".join(command)
        if rendered == "ruff check .":
            return 1
        return 0

    code = run_verify(
        root,
        profile="fast",
        skip_pytest=True,
        runner=runner,
        sha_reader=lambda _root: "unknown",
    )
    captured = capsys.readouterr()
    summary = _summary(captured.out)
    log_path = Path(str(_steps(summary)[0]["log_path"]))
    assert code == 1
    assert summary["passed"] is False
    assert log_path.is_file()
    assert log_path.parent.is_dir()
    assert log_path.parent.name.startswith("mybot-check-")


def test_check_main_accepts_profile_full_for_missing_root() -> None:
    missing = REPO_ROOT / "does-not-exist-check-root"
    assert main(["--root", str(missing), "--profile", "full"]) == 1


def _repo_and_logs(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "repo"
    log_dir = tmp_path / "logs"
    root.mkdir()
    return root, log_dir


def _summary(output: str) -> dict[str, object]:
    for line in reversed(output.splitlines()):
        stripped = line.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            loaded_obj: object = json.loads(stripped)
            return _as_dict(loaded_obj)
    raise AssertionError("missing JSON summary")


def _as_dict(value: object) -> dict[str, object]:
    assert isinstance(value, Mapping)
    mapping = cast(Mapping[object, object], value)
    loaded: dict[str, object] = {}
    for key_obj, item in mapping.items():
        assert isinstance(key_obj, str)
        loaded[key_obj] = item
    return loaded


def _steps(summary: dict[str, object]) -> list[dict[str, object]]:
    raw = summary["steps"]
    assert isinstance(raw, list)
    items = cast(list[object], raw)
    return [_as_dict(item) for item in items]


def _step_named(summary: dict[str, object], name: str) -> dict[str, object]:
    for step in _steps(summary):
        if step["name"] == name:
            return step
    raise AssertionError(f"missing step {name}")


def _lane_command(lane: str) -> tuple[str, ...]:
    return (sys.executable, "-m", "tools.ci.lane", "run", "--lane", lane)


def _repo_guard_command() -> tuple[str, ...]:
    return (
        sys.executable,
        "-m",
        "tools.ci.repo_guard",
        "--base",
        "origin/main",
        "--head",
        ".",
    )
