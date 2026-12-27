"""Single-command local L0 runner."""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

_DEFAULT_ROOT = Path(__file__).resolve().parents[2]
_SHA_FALLBACK = "unknown"
_PROFILES = ("fast", "full")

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


@dataclass(frozen=True)
class StepResult:
    name: str
    status: str
    duration_s: float
    log_path: Path
    exit_code: int


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.ci.check",
        description=(
            "一条命令跑完本机 L0：ruff、pyright、comment-ban、"
            "md-guard、import-guard、archgate、注册表与 L0 用例。"
            " --profile full 再顺序跑 L1、L2、Web UI 构建与 Playwright。"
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
        help="fast 保持现有 L0 行为；full 顺序跑 L0、L1、L2、Web UI 构建与 Playwright",
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=None,
        help="步骤日志目录；默认使用临时目录，且不得指向仓库根",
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
                CommandSpec(command=("npm", "run", "build"), cwd=root / "components/web_ui"),
            ),
        ),
        VerifyStep(
            name="playwright",
            commands=(
                CommandSpec(command=("npx", "playwright", "test"), cwd=root / "testing/web_ui"),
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
    resolved_log_dir = _prepare_log_dir(root, log_dir)
    if resolved_log_dir is None:
        return 1
    steps = (
        full_steps(root, skip_pytest=skip_pytest)
        if profile == "full"
        else fast_steps(root, skip_pytest=skip_pytest)
    )
    now = clock or time.perf_counter
    read_sha = sha_reader or git_head_sha
    started = now()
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
        if result.status == "FAIL":
            failed = True
            if not keep_going:
                break
    total = now() - started
    _print_summary(
        sha=read_sha(root),
        profile=profile,
        results=results,
        total_s=total,
        failed=failed,
    )
    if profile == "fast":
        if failed:
            failed_names = [item.name for item in results if item.status == "FAIL"]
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


def _prepare_log_dir(root: Path, log_dir: Path | None) -> Path | None:
    if log_dir is None:
        return Path(tempfile.mkdtemp(prefix="mybot-check-"))
    resolved = log_dir if log_dir.is_absolute() else (Path.cwd() / log_dir)
    resolved = resolved.resolve()
    if resolved == root.resolve():
        print("check: --log-dir 不得指向仓库根", file=sys.stderr)
        return None
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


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
    chunks: list[str] = []
    exit_code = 0
    for spec in step.commands:
        command_code, output = _execute_logged(spec, runner=runner)
        chunks.append(output)
        if command_code != 0:
            exit_code = command_code
            if not keep_going:
                break
    log_path.write_text("".join(chunks), encoding="utf-8")
    duration = clock() - started
    status = "PASS" if exit_code == 0 else "FAIL"
    if status == "PASS":
        print(f"check: {step.name} 通过", flush=True)
    else:
        print(f"check: {step.name} 失败（退出码 {exit_code}）", flush=True)
    return StepResult(
        name=step.name,
        status=status,
        duration_s=duration,
        log_path=log_path,
        exit_code=exit_code,
    )


def _execute_logged(spec: CommandSpec, *, runner: StepRunner | None) -> tuple[int, str]:
    rendered = " ".join(spec.command)
    header = f"$ {rendered}\ncwd: {spec.cwd}\n"
    if runner is not None:
        code = runner(spec.command, spec.cwd)
        return code, f"{header}exit: {code}\n"
    try:
        completed = subprocess.run(
            list(spec.command),
            cwd=spec.cwd,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as exc:
        detail = f"{exc}\n"
        print(detail, end="", file=sys.stderr, flush=True)
        return 1, f"{header}{detail}exit: 1\n"
    stdout = completed.stdout or ""
    stderr = completed.stderr or ""
    if stdout:
        print(stdout, end="", flush=True)
    if stderr:
        print(stderr, end="", file=sys.stderr, flush=True)
    return completed.returncode, f"{header}{stdout}{stderr}exit: {completed.returncode}\n"


def _print_summary(
    *,
    sha: str,
    profile: str,
    results: Sequence[StepResult],
    total_s: float,
    failed: bool,
) -> None:
    print("check: summary", flush=True)
    print(f"head: {sha}", flush=True)
    print(f"profile: {profile}", flush=True)
    for item in results:
        line = f"{item.name}: {item.status} {item.duration_s:.3f}s"
        if item.status == "FAIL":
            line += f" log={item.log_path}"
        print(line, flush=True)
    print(f"total: {total_s:.3f}s", flush=True)
    print("result: FAIL" if failed else "result: PASS", flush=True)


def _safe_log_name(name: str) -> str:
    return "".join(char if char.isalnum() else "-" for char in name).strip("-") or "step"


if __name__ == "__main__":
    raise SystemExit(main())
