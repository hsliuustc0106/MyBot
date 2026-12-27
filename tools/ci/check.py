"""Single-command local L0 runner."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO

_DEFAULT_ROOT = Path(__file__).resolve().parents[2]
_SHA_FALLBACK = "unknown"
_PROFILES = ("fast", "full")
_PLAYWRIGHT_ARTIFACT = "tmp/playwright"

StepRunner = Callable[[Sequence[str], Path], int]
Clock = Callable[[], float]
ShaReader = Callable[[Path], str]


@dataclass(frozen=True)
class CommandSpec:
    command: tuple[str, ...]
    cwd: Path


@dataclass(frozen=True)
class VerifyStep:
    name: str
    commands: tuple[CommandSpec, ...]
    artifact_path: str | None = None


@dataclass(frozen=True)
class StepResult:
    name: str
    duration_s: float
    log_path: Path
    exit_code: int
    artifact_path: str | None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.ci.check",
        description=(
            "一条命令跑完本机 L0：ruff、pyright、comment-ban、"
            "md-guard、import-guard、archgate、注册表与 L0 用例。"
            " --profile full 再顺序跑 L1、L2、Web UI、Playwright 与 repo_guard。"
        ),
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=_DEFAULT_ROOT,
        help="仓库根目录",
    )
    parser.add_argument(
        "--skip-pytest",
        action="store_true",
        help="跳过 L0 用例运行，便于快速静态检查",
    )
    parser.add_argument(
        "--keep-going",
        action="store_true",
        help="某步失败后继续跑完剩余步骤，最后仍以非零状态退出",
    )
    parser.add_argument(
        "--profile",
        choices=_PROFILES,
        default="fast",
        help="fast 保持现有 L0 行为；full 顺序跑 L0、L1、L2、Web UI、Playwright 与 repo_guard",
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=None,
        help="步骤日志目录；默认使用临时目录，且不得位于仓库根之内",
    )
    return parser


def l0_steps(*, skip_pytest: bool) -> tuple[tuple[str, tuple[str, ...]], ...]:
    steps: list[tuple[str, tuple[str, ...]]] = [
        ("ruff check", ("ruff", "check", ".")),
        ("ruff format", ("ruff", "format", "--check", ".")),
        ("pyright", ("pyright",)),
        ("comment ban", (sys.executable, "-m", "tools.ci.comment_ban")),
        ("md guard", (sys.executable, "-m", "tools.ci.md_guard")),
        ("import guard", (sys.executable, "-m", "tools.ci.import_guard")),
        ("archgate", (sys.executable, "-m", "tools.archgate")),
        ("lane validate", (sys.executable, "-m", "tools.ci.lane", "validate")),
    ]
    if not skip_pytest:
        steps.append(
            (
                "lane run L0",
                (sys.executable, "-m", "tools.ci.lane", "run", "--lane", "L0"),
            )
        )
    return tuple(steps)


def full_steps(root: Path, *, skip_pytest: bool) -> tuple[VerifyStep, ...]:
    l0_commands = tuple(
        CommandSpec(command=command, cwd=root)
        for _name, command in l0_steps(skip_pytest=skip_pytest)
    )
    return (
        VerifyStep(name="L0", commands=l0_commands),
        VerifyStep(
            name="L1",
            commands=(
                CommandSpec(
                    command=(sys.executable, "-m", "tools.ci.lane", "run", "--lane", "L1"),
                    cwd=root,
                ),
            ),
        ),
        VerifyStep(
            name="L2",
            commands=(
                CommandSpec(
                    command=(sys.executable, "-m", "tools.ci.lane", "run", "--lane", "L2"),
                    cwd=root,
                ),
            ),
        ),
        VerifyStep(
            name="web ui build",
            commands=(
                CommandSpec(command=("npm", "ci"), cwd=root / "components/web_ui"),
                CommandSpec(command=("npm", "run", "build"), cwd=root / "components/web_ui"),
            ),
        ),
        VerifyStep(
            name="playwright",
            commands=(
                CommandSpec(command=("npm", "ci"), cwd=root / "testing/web_ui"),
                CommandSpec(command=("npx", "playwright", "test"), cwd=root / "testing/web_ui"),
            ),
            artifact_path=_PLAYWRIGHT_ARTIFACT,
        ),
        VerifyStep(
            name="repo guard",
            commands=(
                CommandSpec(
                    command=(
                        sys.executable,
                        "-m",
                        "tools.ci.repo_guard",
                        "--base",
                        "origin/main",
                        "--head",
                        ".",
                    ),
                    cwd=root,
                ),
            ),
        ),
    )


def fast_steps(root: Path, *, skip_pytest: bool) -> tuple[VerifyStep, ...]:
    return tuple(
        VerifyStep(name=name, commands=(CommandSpec(command=command, cwd=root),))
        for name, command in l0_steps(skip_pytest=skip_pytest)
    )


def run_command(command: Sequence[str], cwd: Path) -> int:
    completed = subprocess.run(list(command), cwd=cwd, check=False)
    return completed.returncode


def git_head_sha(root: Path) -> str:
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError:
        return _SHA_FALLBACK
    sha = completed.stdout.strip()
    if completed.returncode == 0 and len(sha) == 40:
        return sha
    return _SHA_FALLBACK


def run_l0(
    root: Path,
    *,
    skip_pytest: bool = False,
    keep_going: bool = False,
    runner: StepRunner | None = None,
) -> int:
    execute = runner or run_command
    failed: list[str] = []
    for name, command in l0_steps(skip_pytest=skip_pytest):
        print(f"check: {name}", flush=True)
        code = execute(command, root)
        if code == 0:
            print(f"check: {name} 通过", flush=True)
            continue
        print(f"check: {name} 失败（退出码 {code}）", flush=True)
        failed.append(name)
        if not keep_going:
            print("check: L0 失败", flush=True)
            return 1
    if failed:
        print("check: L0 失败：" + ", ".join(failed), flush=True)
        return 1
    print("check: L0 通过", flush=True)
    return 0


def run_verify(
    root: Path,
    *,
    profile: str = "fast",
    skip_pytest: bool = False,
    keep_going: bool = False,
    log_dir: Path | None = None,
    runner: StepRunner | None = None,
    clock: Clock | None = None,
    sha_reader: ShaReader | None = None,
) -> int:
    prepared = _prepare_log_dir(root, log_dir)
    if prepared is None:
        return 1
    resolved_log_dir, ephemeral = prepared
    steps = (
        full_steps(root, skip_pytest=skip_pytest)
        if profile == "full"
        else fast_steps(root, skip_pytest=skip_pytest)
    )
    now = clock or time.perf_counter
    read_sha = sha_reader or git_head_sha
    results: list[StepResult] = []
    failed = False
    for index, step in enumerate(steps, start=1):
        result = _run_verify_step(
            step,
            index=index,
            log_dir=resolved_log_dir,
            keep_going=keep_going,
            runner=runner,
            clock=now,
        )
        results.append(result)
        if result.exit_code != 0:
            failed = True
            if not keep_going:
                break
    _print_summary(
        sha=read_sha(root),
        profile=profile,
        results=results,
        passed=not failed,
    )
    if profile == "fast":
        if failed:
            failed_names = [item.name for item in results if item.exit_code != 0]
            if keep_going and failed_names:
                print("check: L0 失败：" + ", ".join(failed_names), flush=True)
            else:
                print("check: L0 失败", flush=True)
        else:
            print("check: L0 通过", flush=True)
    elif failed:
        print("check: full 失败", flush=True)
    else:
        print("check: full 通过", flush=True)
    if ephemeral and not failed:
        shutil.rmtree(resolved_log_dir, ignore_errors=True)
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if not root.exists() or not root.is_dir():
        print(f"check: root does not exist or is not a directory: {root}", file=sys.stderr)
        return 1
    return run_verify(
        root,
        profile=str(args.profile),
        skip_pytest=bool(args.skip_pytest),
        keep_going=bool(args.keep_going),
        log_dir=args.log_dir,
    )


def _prepare_log_dir(root: Path, log_dir: Path | None) -> tuple[Path, bool] | None:
    if log_dir is None:
        created = Path(tempfile.mkdtemp(prefix="mybot-check-"))
        if created.resolve().is_relative_to(root.resolve()):
            shutil.rmtree(created, ignore_errors=True)
            print("check: 默认日志目录落在仓库根之内", file=sys.stderr)
            return None
        return created, True
    resolved = log_dir if log_dir.is_absolute() else (Path.cwd() / log_dir)
    resolved = resolved.resolve()
    if resolved.is_relative_to(root.resolve()):
        print("check: --log-dir 不得位于仓库根之内", file=sys.stderr)
        return None
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved, False


def _run_verify_step(
    step: VerifyStep,
    *,
    index: int,
    log_dir: Path,
    keep_going: bool,
    runner: StepRunner | None,
    clock: Clock,
) -> StepResult:
    log_path = log_dir / f"{index:02d}-{_safe_log_name(step.name)}.log"
    print(f"check: {step.name}", flush=True)
    started = clock()
    exit_code = 0
    with log_path.open("w", encoding="utf-8") as log_file:
        for spec in step.commands:
            command_code = _execute_logged(spec, log_file=log_file, runner=runner)
            if command_code != 0:
                exit_code = command_code
                if not keep_going:
                    break
    duration = clock() - started
    if exit_code == 0:
        print(f"check: {step.name} 通过", flush=True)
    else:
        print(f"check: {step.name} 失败（退出码 {exit_code}）", flush=True)
    return StepResult(
        name=step.name,
        duration_s=duration,
        log_path=log_path,
        exit_code=exit_code,
        artifact_path=step.artifact_path,
    )


def _execute_logged(
    spec: CommandSpec,
    *,
    log_file: IO[str],
    runner: StepRunner | None,
) -> int:
    rendered = " ".join(spec.command)
    header = f"$ {rendered}\ncwd: {spec.cwd}\n"
    log_file.write(header)
    log_file.flush()
    if runner is not None:
        code = runner(spec.command, spec.cwd)
        log_file.write(f"exit: {code}\n")
        log_file.flush()
        return code
    try:
        process = subprocess.Popen(
            list(spec.command),
            cwd=spec.cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except OSError as exc:
        detail = f"{exc}\n"
        print(detail, end="", file=sys.stderr, flush=True)
        log_file.write(detail)
        log_file.write("exit: 1\n")
        log_file.flush()
        return 1
    if process.stdout is None:
        process.kill()
        log_file.write("exit: 1\n")
        log_file.flush()
        return 1
    for line in process.stdout:
        print(line, end="", flush=True)
        log_file.write(line)
        log_file.flush()
    code = process.wait()
    log_file.write(f"exit: {code}\n")
    log_file.flush()
    return code


def _print_summary(
    *,
    sha: str,
    profile: str,
    results: Sequence[StepResult],
    passed: bool,
) -> None:
    payload = {
        "head_sha": sha,
        "profile": profile,
        "passed": passed,
        "steps": [_step_payload(item) for item in results],
    }
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def _step_payload(item: StepResult) -> dict[str, object]:
    payload: dict[str, object] = {
        "name": item.name,
        "exit_code": item.exit_code,
        "duration_s": round(item.duration_s, 3),
        "log_path": str(item.log_path),
    }
    if item.artifact_path is not None:
        payload["artifact_path"] = item.artifact_path
    return payload


def _safe_log_name(name: str) -> str:
    return "".join(char if char.isalnum() else "-" for char in name).strip("-") or "step"


if __name__ == "__main__":
    raise SystemExit(main())
