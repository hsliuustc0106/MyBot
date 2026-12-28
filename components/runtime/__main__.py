"""CLI entry: python -m runtime --db PATH --token TOKEN [--harness dsh|fake]."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from gateway_local.api import LOOPBACK_HOST
from runtime.api import RuntimeConfig, assemble


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MyBot local CHAT-C1 runtime")
    parser.add_argument("--db", type=Path, required=True, help="SQLite 控制库路径")
    parser.add_argument("--token", required=True, help="session.open 握手令牌")
    parser.add_argument("--host", default="127.0.0.1")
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
            "slow_reply",
        ),
        default="reply",
    )
    parser.add_argument("--reply-text", default="hello from fake")
    parser.add_argument("--slow-delay", type=float, default=0.12)
    parser.add_argument("--dsh-home", type=Path)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--llm-base-url")
    parser.add_argument("--api-key", default="dummy-dsh-key")
    parser.add_argument("--static-dir", type=Path)
    parser.add_argument("--test-tools", action="store_true")
    parser.add_argument("--disable-host-mcp", action="store_true")
    return parser.parse_args(argv)


async def run(args: argparse.Namespace) -> None:
    if args.host != LOOPBACK_HOST:
        raise SystemExit("gateway_local 只能绑定 127.0.0.1")
    assembled = assemble(
        RuntimeConfig(
            db_path=args.db,
            token=args.token,
            host=args.host,
            port=args.port,
            harness=args.harness,
            fake_script=args.script,
            fake_reply_text=args.reply_text,
            fake_slow_delay_s=args.slow_delay,
            dsh_home=args.dsh_home,
            workspace=args.workspace,
            llm_base_url=args.llm_base_url,
            api_key=args.api_key,
            static_dir=args.static_dir,
            test_tools=args.test_tools,
            enable_host_mcp=not args.disable_host_mcp,
        )
    )
    url = await assembled.start()
    print(f"READY {url}", flush=True)
    try:
        await asyncio.Future()
    finally:
        await assembled.stop()


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()
