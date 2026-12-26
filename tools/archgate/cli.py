"""Command-line entry for archgate."""

from __future__ import annotations

import argparse
from pathlib import Path

from tools.archgate.engine import check_repo

_DEFAULT_ROOT = Path(__file__).resolve().parents[2]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.archgate",
        description=(
            "运行 archgate 规则 AG-01 至 AG-09。AG-09 只发出警告；其余规则失败时以非零状态退出。"
        ),
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=_DEFAULT_ROOT,
        help="要检查的仓库或夹具根目录",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if not root.exists() or not root.is_dir():
        print(f"archgate: root does not exist or is not a directory: {root}")
        return 1
    result = check_repo(root)
    for warning in result.warnings:
        print(f"WARNING {warning.format()}")
    if result.ok:
        print(f"archgate: AG-01..AG-06 passed ({root})")
        print(
            f"archgate: AG-07..AG-08 passed; AG-09 warning-only ({len(result.warnings)} warning(s))"
        )
        return 0
    print(f"archgate: {len(result.violations)} violation(s) in {root}")
    for violation in result.violations:
        print(violation.format())
    return 1
