"""Trusted repo-guard entry point: weakening detection plus main's pytest suite.

削弱检测用静态 AST 收集测试 node id，不 import、不执行 base 或 head 树中的代码。
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from tools.ci.weaken import compare_trees, format_report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "用 main 上的闸门做削弱检测；"
            "再用 trusted/ 中 main 的 pytest 检查仓库结构（MYBOT_REPO_ROOT 指向 PR 树）。"
        ),
    )
    parser.add_argument("--base", type=Path, required=True, help="可信的 main/base 检出目录")
    parser.add_argument("--head", type=Path, required=True, help="PR head 检出目录")
    parser.add_argument(
        "--skip-pytest",
        action="store_true",
        help="只跑削弱检测，不跑 pytest（供单测使用）",
    )
    args = parser.parse_args(argv)

    base = args.base.resolve()
    head = args.head.resolve()
    if not base.is_dir() or not head.is_dir():
        print("repo-guard：--base 与 --head 必须是已存在的目录", file=sys.stderr)
        return 2

    try:
        report = compare_trees(base, head)
    except Exception as exc:
        print("repo-guard 削弱检测报告")
        print("发现问题：")
        print(f"- [detector-crash] 削弱检测未能完成：{type(exc).__name__}: {exc}")
        print("结果：失败")
        return 1
    print(format_report(report))
    weaken_failed = report.failed

    pytest_failed = False
    if not args.skip_pytest:
        print(
            "repo-guard：从 trusted/ 运行 main 的 pytest；"
            "MYBOT_REPO_ROOT 指向 PR 树，骨架测试只读取该树中的文件"
        )
        pytest_failed = run_trusted_pytest(base, head) != 0
        if pytest_failed:
            print("repo-guard：main 的 pytest 在结构检查中失败")
        else:
            print("repo-guard：main 的 pytest 结构检查通过")

    if weaken_failed or pytest_failed:
        return 1
    return 0


def run_trusted_pytest(base: Path, head: Path) -> int:
    env = os.environ.copy()
    env["MYBOT_REPO_ROOT"] = str(head)
    completed = subprocess.run(
        [sys.executable, "-m", "pytest"],
        cwd=base,
        env=env,
        check=False,
    )
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
