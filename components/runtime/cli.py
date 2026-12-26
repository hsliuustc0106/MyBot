"""CLI for `mybot start`."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from gateway_local.api import LOOPBACK_HOST
from runtime.instance_lock import InstanceBusy
from runtime.launch import LaunchOptions, browser_disabled, resolve_harness, serve_until_stopped


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="mybot", description="MyBot 本机服务端")
    sub = parser.add_subparsers(dest="command", required=True)
    start = sub.add_parser("start", help="启动本机服务端并打开浏览器")
    start.add_argument("--host", default=LOOPBACK_HOST)
    start.add_argument("--port", type=int, default=0)
    start.add_argument("--data-dir", type=Path)
    start.add_argument("--no-open", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    if args.command != "start":
        raise SystemExit(2)
    if args.host != LOOPBACK_HOST:
        print("只能绑定 127.0.0.1", file=sys.stderr)
        raise SystemExit(2)
    options = LaunchOptions(
        host=args.host,
        port=args.port,
        data_dir=args.data_dir,
        open_browser=not browser_disabled(args.no_open),
        harness=resolve_harness(),
    )
    try:
        asyncio.run(serve_until_stopped(options))
    except InstanceBusy as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1) from exc
    except KeyboardInterrupt:
        return
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1) from exc
