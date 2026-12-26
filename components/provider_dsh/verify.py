"""Startup checks for the pinned DSH version and post-patch checksums."""

from __future__ import annotations

from harness.api import HarnessUnavailable
from provider_dsh.setup_dsh import verify_runtime


def require_patched_runtime() -> None:
    try:
        verify_runtime()
    except Exception as exc:
        raise HarnessUnavailable("dsh runtime is not the patched pinned build") from exc
