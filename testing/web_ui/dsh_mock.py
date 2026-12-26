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
    replies: list[str] = []
    for item in cast(list[object], loaded):
        if not isinstance(item, str):
            raise SystemExit("reply items must be strings")
        replies.append(item)
    mock = LlmMock()
    mock.start()
    for reply in replies:
        mock.enqueue("success", text=reply)
    print(f"MOCK {mock.base_url}", flush=True)
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        mock.stop()


if __name__ == "__main__":
    main(sys.argv)
