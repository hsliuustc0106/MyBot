"""One-command entry for pinned DSH install, patch, and checksum verification."""

from __future__ import annotations

import sys
from pathlib import Path


def main() -> int:
    components = Path(__file__).resolve().parents[1]
    if str(components) not in sys.path:
        sys.path.insert(0, str(components))
    from provider_dsh.setup_dsh import main as setup_main

    return setup_main()


if __name__ == "__main__":
    raise SystemExit(main())
