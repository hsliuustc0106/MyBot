"""One-command entry for pinned DSH install, patch, and checksum verification."""

from __future__ import annotations

from provider_dsh.setup_dsh import main as setup_main


def main() -> int:
    return setup_main()


if __name__ == "__main__":
    raise SystemExit(main())
