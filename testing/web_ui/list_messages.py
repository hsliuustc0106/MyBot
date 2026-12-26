"""Print message.list JSON for a running gateway. Token comes from MYBOT_UI_TOKEN."""

from __future__ import annotations

import asyncio
import json
import os
import sys

from testing.chat_c1.client import ChatC1Client


async def run(url: str, token: str) -> None:
    client = ChatC1Client(url, timeout=5.0)
    try:
        await client.connect()
        await client.open_session(token)
        listed = await client.request("message.list", {"session_id": client.session_id})
        print(json.dumps(listed["messages"], ensure_ascii=False))
    finally:
        await client.close()


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: list_messages.py WS_URL")
    token = os.environ.get("MYBOT_UI_TOKEN")
    if token is None or token == "":
        raise SystemExit("MYBOT_UI_TOKEN is required")
    asyncio.run(run(sys.argv[1], token))


if __name__ == "__main__":
    main()
