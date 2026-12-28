"""Start llm_mock and enqueue scripted replies for Playwright."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import cast

from testing.fakes.llm_mock import LlmMock


def main(argv: list[str]) -> None:
    replies_path = Path(argv[1])
    loaded = json.loads(replies_path.read_text(encoding="utf-8"))
    if not isinstance(loaded, list):
        raise SystemExit("replies must be a JSON array")
    mock = LlmMock()
    mock.start()
    for item in cast(list[object], loaded):
        enqueue_item(mock, item)
    print(f"MOCK {mock.base_url}", flush=True)
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        mock.stop()


def enqueue_item(mock: LlmMock, item: object) -> None:
    if isinstance(item, str):
        mock.enqueue("success", text=item)
        return
    if not isinstance(item, dict):
        raise SystemExit("reply items must be strings or objects")
    typed = cast(dict[object, object], item)
    script = typed.get("script")
    if script == "success":
        text = typed.get("text")
        if not isinstance(text, str):
            raise SystemExit("success script requires text")
        mock.enqueue("success", text=text)
        return
    if script == "tool_call":
        calls = typed.get("calls")
        if not isinstance(calls, list):
            raise SystemExit("tool_call script requires calls")
        mock.enqueue("tool_call", calls=calls)
        return
    if script == "stall":
        mock.enqueue("stall")
        return
    if script == "slow_success":
        text = typed.get("text")
        delay = typed.get("delay_s", 0.4)
        mock.enqueue(
            "slow_success",
            text=text if isinstance(text, str) else "ok",
            delay_s=float(delay) if isinstance(delay, int | float) else 0.4,
        )
        return
    raise SystemExit("unknown mock script")


if __name__ == "__main__":
    main(sys.argv)
