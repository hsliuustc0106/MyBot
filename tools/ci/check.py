"""Single-command local L0 runner."""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

_DEFAULT_ROOT = Path(__file__).resolve().parents[2]

StepRunner = Callable[[Sequence[str], Path], int]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.ci.check",
        description=(
            "一条命令跑完本机 L0：ruff、pyright、comment-ban、"
            "md-guard、import-guard、archgate、注册表与 L0 用例。"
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


def run_command(command: Sequence[str], cwd: Path) -> int:
    completed = subprocess.run(list(command), cwd=cwd, check=False)
    return completed.returncode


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


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if not root.exists() or not root.is_dir():
        print(f"check: root does not exist or is not a directory: {root}", file=sys.stderr)
        return 1
    return run_l0(
        root,
        skip_pytest=bool(args.skip_pytest),
        keep_going=bool(args.keep_going),
    )


if __name__ == "__main__":
    raise SystemExit(main())
