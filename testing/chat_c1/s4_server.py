"""Test-only runtime entry that injects hold-before-commit and pid-file hooks."""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path


def _ensure_import_path() -> None:
    root = Path(__file__).resolve().parents[2]
    components = root / "components"
    for entry in (str(root), str(components)):
        if entry not in sys.path:
            sys.path.insert(0, entry)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="S4 hooked runtime")
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--token", required=True)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--harness", choices=("dsh", "fake"), default="dsh")
    parser.add_argument(
        "--script",
        choices=(
            "reply",
            "stall",
            "cancel_latency",
            "fail",
            "crash_mid_turn",
            "complete_but_not_durable",
            "late_chunks_after_cancel",
            "persist_fail",
        ),
        default="reply",
    )
    parser.add_argument("--dsh-home", type=Path)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--llm-base-url")
    parser.add_argument("--hold-before-commit", type=Path)
    parser.add_argument("--pid-file", type=Path)
    parser.add_argument("--test-tools", action="store_true")
    parser.add_argument("--disable-host-mcp", action="store_true")
    return parser.parse_args(argv)


async def run(args: argparse.Namespace) -> None:
    from runtime.api import RuntimeConfig, assemble

    hold = args.hold_before_commit

    def _hold(turn: object) -> None:
        if hold is None:
            return
        run_id = getattr(turn, "run_id", "")
        hold.write_text(str(run_id), encoding="utf-8")
        deadline = time.monotonic() + 30
        while hold.exists() and time.monotonic() < deadline:
            time.sleep(0.01)

    assembled = assemble(
        RuntimeConfig(
            db_path=args.db,
            token=args.token,
            port=args.port,
            harness=args.harness,
            fake_script=args.script,
            dsh_home=args.dsh_home,
            workspace=args.workspace,
            llm_base_url=args.llm_base_url,
            test_tools=args.test_tools,
            enable_host_mcp=not args.disable_host_mcp,
        ),
        before_commit=_hold if hold is not None else None,
    )
    url = await assembled.start()
    if args.pid_file is not None:
        pid = getattr(assembled.harness, "pid", None)
        if isinstance(pid, int):
            args.pid_file.write_text(str(pid), encoding="utf-8")
    print(f"READY {url}", flush=True)
    try:
        await asyncio.Future()
    finally:
        await assembled.stop()


def main(argv: list[str] | None = None) -> None:
    _ensure_import_path()
    args = parse_args(argv)
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()
