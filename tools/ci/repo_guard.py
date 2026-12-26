"""Trusted repo-guard entry point: weakening detection plus main's structural pytest.

削弱检测用静态 AST 收集测试 node id，不 import、不执行 base 或 head 树中的代码。
pytest 只跑 tools/archgate/tests 与 tools/ci/tests，不跑 components/。
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from tools.ci.weaken import compare_trees, format_report

STRUCTURAL_PYTEST_PATHS: tuple[str, ...] = (
    "tools/archgate/tests",
    "tools/ci/tests",
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "用 main 上的闸门做削弱检测；"
            "再用 trusted/ 中 main 的结构测试检查仓库（MYBOT_REPO_ROOT 指向 PR 树）。"
        ),
    )
    parser.add_argument(
        "--base",
        required=True,
        help="可信的 main/base 检出目录，或 git 引用（如 origin/main）",
    )
    parser.add_argument("--head", type=Path, required=True, help="PR head 检出目录")
    parser.add_argument(
        "--skip-pytest",
        action="store_true",
        help="只跑削弱检测，不跑 pytest（供单测使用）",
    )
    args = parser.parse_args(argv)

    head = args.head.resolve()
    if not head.is_dir():
        print("repo-guard：--head 必须是已存在的目录", file=sys.stderr)
        return 2

    try:
        with materialize_base(args.base) as base:
            return _run_guard(base, head, skip_pytest=bool(args.skip_pytest))
    except FileNotFoundError as exc:
        print(f"repo-guard：{exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:
        print(f"repo-guard：{exc}", file=sys.stderr)
        return 2


def _run_guard(base: Path, head: Path, *, skip_pytest: bool) -> int:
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
    if not skip_pytest:
        print(
            "repo-guard：从 trusted/ 运行 main 的结构测试；"
            "MYBOT_REPO_ROOT 指向 PR 树，只读取该树中的文件"
        )
        pytest_failed = run_trusted_pytest(base, head) != 0
        if pytest_failed:
            print("repo-guard：main 的 pytest 在结构检查中失败")
        else:
            print("repo-guard：main 的 pytest 结构检查通过")

    if weaken_failed or pytest_failed:
        return 1
    return 0


@contextmanager
def materialize_base(spec: str) -> Generator[Path]:
    candidate = Path(spec)
    if candidate.is_dir():
        yield candidate.resolve()
        return

    git_root = _git_toplevel()
    if git_root is None:
        raise FileNotFoundError(f"--base 既不是目录，当前也不在 git 仓库中：{spec}")

    verified = _git_commit(git_root, spec)
    parent = Path(tempfile.mkdtemp(prefix="mybot-repo-guard-"))
    target = parent / "base"
    target.mkdir()
    try:
        archived = subprocess.run(
            ["git", "-C", str(git_root), "archive", "--format=tar", verified],
            check=False,
            capture_output=True,
        )
        if archived.returncode != 0:
            detail = archived.stderr.decode("utf-8", errors="replace").strip() or "git archive 失败"
            raise RuntimeError(f"无法导出 git 引用 {spec}：{detail}")
        extracted = subprocess.run(
            ["tar", "-xf", "-", "-C", str(target)],
            check=False,
            input=archived.stdout,
            capture_output=True,
        )
        if extracted.returncode != 0:
            detail = extracted.stderr.decode("utf-8", errors="replace").strip() or "tar 解包失败"
            raise RuntimeError(f"无法展开 git 引用 {spec}：{detail}")
        _copy_git_exclude(git_root, target)
        yield target.resolve()
    finally:
        shutil.rmtree(parent, ignore_errors=True)


def _copy_git_exclude(git_root: Path, target: Path) -> None:
    source = git_root / ".git" / "info" / "exclude"
    if not source.is_file():
        return
    destination = target / ".git" / "info" / "exclude"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(source.read_bytes())


def _git_toplevel() -> Path | None:
    completed = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        return None
    root = completed.stdout.strip()
    return Path(root) if root else None


def _git_commit(git_root: Path, spec: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(git_root), "rev-parse", "--verify", f"{spec}^{{commit}}"],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise FileNotFoundError(f"--base 既不是已存在的目录，也不是有效的 git 引用：{spec}")
    commit = completed.stdout.strip()
    if not commit:
        raise FileNotFoundError(f"--base 无法解析为 git 提交：{spec}")
    return commit


def run_trusted_pytest(base: Path, head: Path) -> int:
    env = os.environ.copy()
    env["MYBOT_REPO_ROOT"] = str(head)
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", *STRUCTURAL_PYTEST_PATHS],
        cwd=base,
        env=env,
        check=False,
    )
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
