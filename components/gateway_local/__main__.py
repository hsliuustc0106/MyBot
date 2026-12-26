"""CLI entry: python -m gateway_local --db PATH --token TOKEN [--script NAME]."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path


def _ensure_import_path() -> None:
    root = Path(__file__).resolve().parents[2]
    components = root / "components"
    for entry in (str(root), str(components)):
        if entry not in sys.path:
            sys.path.insert(0, entry)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MyBot local CHAT-C1 gateway")
    parser.add_argument("--db", type=Path, required=True, help="SQLite 控制库路径")
    parser.add_argument("--token", required=True, help="session.open 握手令牌")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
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
        ),
        default="reply",
    )
    parser.add_argument("--reply-text", default="hello from fake")
    return parser.parse_args(argv)


async def run(args: argparse.Namespace) -> None:
    from testing.fakes.harness_fake import SCRIPTS, FakeHarness, ScriptName

    from control_store.api import ControlStore
    from gateway_local.api import LOOPBACK_HOST, GatewayLocal
    from session_manager.api import SessionManager

    if args.host != LOOPBACK_HOST:
        raise SystemExit("gateway_local 只能绑定 127.0.0.1")
    script = args.script
    if script not in SCRIPTS:
        raise SystemExit(f"unknown script {script}")
    typed_script: ScriptName = script
    store = ControlStore(args.db)
    harness = FakeHarness(typed_script, reply_text=args.reply_text)
    manager = SessionManager(store, harness)
    gateway = GatewayLocal(manager, token=args.token, host=args.host, port=args.port)
    url = await gateway.start()
    print(f"READY {url}", flush=True)
    try:
        await asyncio.Future()
    finally:
        await gateway.stop()
        store.close()


def main(argv: list[str] | None = None) -> None:
    _ensure_import_path()
    args = parse_args(argv)
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()
