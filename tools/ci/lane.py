"""Lane selection and execution CLI for the case registry."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

if __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.ci.registry import (
    Case,
    cases_for_lane,
    validate_registry,
)

_DEFAULT_ROOT = Path(__file__).resolve().parents[2]
_LANES = ("L0", "L1", "L2", "L3")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.ci.lane",
        description="校验用例注册表，并按 lane 列出或运行用例。失败时以非零状态退出。",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=_DEFAULT_ROOT,
        help="仓库根目录",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("validate", help="校验 testing/catalog/cases.yaml")

    list_parser = subparsers.add_parser("list", help="列出注册用例")
    list_parser.add_argument("--lane", choices=_LANES, help="只列出指定 lane")
    list_parser.add_argument(
        "--include-quarantined",
        action="store_true",
        help="列出时包含 quarantined 用例",
    )

    run_parser = subparsers.add_parser("run", help="按 lane 运行 active 用例")
    run_parser.add_argument("--lane", choices=_LANES, required=True, help="要运行的 lane")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if not root.exists() or not root.is_dir():
        print(f"lane: root does not exist or is not a directory: {root}", file=sys.stderr)
        return 1

    result = validate_registry(root)
    if not result.ok or result.registry is None:
        print(f"lane: 注册表校验失败（{root}）", file=sys.stderr, flush=True)
        for error in result.errors:
            print(f"- {error}", file=sys.stderr, flush=True)
        return 1

    command = args.command
    if command == "validate":
        print(f"lane: 注册表校验通过（{len(result.registry.cases)} 条用例）", flush=True)
        return 0
    if command == "list":
        include_quarantined = bool(args.include_quarantined)
        lanes = (args.lane,) if args.lane else _LANES
        listed = 0
        for lane in lanes:
            selected = cases_for_lane(
                result.registry,
                lane,
                include_quarantined=include_quarantined,
            )
            for case in selected:
                print(_format_case(case), flush=True)
                listed += 1
        if listed == 0:
            print("lane: 没有匹配的用例", flush=True)
        return 0
    if command == "run":
        return _run_lane(root, result.registry.cases, args.lane)
    parser.error(f"未知命令：{command}")


def _format_case(case: Case) -> str:
    return f"{case.lane}\t{case.status}\t{case.id}\t{case.path}"


def _run_lane(root: Path, cases: tuple[Case, ...], lane: str) -> int:
    selected = tuple(case for case in cases if case.lane == lane and case.status == "active")
    unsupported = tuple(case for case in selected if not case.path.endswith(".py"))
    if unsupported:
        print(f"lane: {lane} 含有不受支持的用例运行器，失败关闭", file=sys.stderr, flush=True)
        for case in unsupported:
            print(f"- {case.id}: {case.path}", file=sys.stderr, flush=True)
        return 1
    python_cases = tuple(case for case in selected if case.path.endswith(".py"))
    if not python_cases:
        print(f"lane: {lane} 没有可运行的 active Python 用例", flush=True)
        return 0
    paths = [case.path for case in python_cases]
    print(f"lane: 运行 {lane} 的 {len(paths)} 个用例", flush=True)
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", *paths],
        cwd=root,
        check=False,
    )
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
