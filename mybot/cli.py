"""Entry point for the `mybot` console script."""

from __future__ import annotations

import sys
from pathlib import Path


def _ensure_import_path() -> None:
    root = Path(__file__).resolve().parents[1]
    components = root / "components"
    for entry in (str(root), str(components)):
        if entry not in sys.path:
            sys.path.insert(0, entry)


def main(argv: list[str] | None = None) -> None:
    _ensure_import_path()
    from runtime.api import main as runtime_main

    runtime_main(argv)


if __name__ == "__main__":
    main()
