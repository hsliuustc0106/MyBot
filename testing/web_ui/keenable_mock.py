"""Start keenable_mock and enqueue one fetch payload for Playwright."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import cast

from testing.fakes.keenable_mock import KeenableMock


def main(argv: list[str]) -> None:
    payload_path = Path(argv[1])
    loaded = json.loads(payload_path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise SystemExit("payload must be a JSON object")
    typed = cast(dict[str, object], loaded)
    content = typed.get("content")
    if not isinstance(content, str):
        raise SystemExit("payload.content must be a string")
    mock = KeenableMock()
    mock.start()
    mock.enqueue("success", content=content)
    print(f"KEENABLE {mock.base_url}", flush=True)
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        mock.stop()


if __name__ == "__main__":
    main(sys.argv)
