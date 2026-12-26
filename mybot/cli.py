"""Entry point for the `mybot` console script."""

from __future__ import annotations

from components.runtime.api import main as runtime_main


def main(argv: list[str] | None = None) -> None:
    runtime_main(argv)


if __name__ == "__main__":
    main()
