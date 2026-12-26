"""Checksum and version verification for the pinned DSH runtime."""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.api import HarnessUnavailable
from provider_dsh.api import DshHarness
from provider_dsh.paths import PATCHED_ACP_INDEX, PINNED_DSH_VERSION
from provider_dsh.setup_dsh import installed_dsh_version, verify_runtime
from provider_dsh.verify import require_patched_runtime


def test_installed_runtime_matches_pinned_version_and_checksum() -> None:
    assert installed_dsh_version() == PINNED_DSH_VERSION
    verify_runtime()
    require_patched_runtime()


def test_tampered_patched_file_fails_startup(tmp_path: Path) -> None:
    original = PATCHED_ACP_INDEX.read_bytes()
    try:
        PATCHED_ACP_INDEX.write_bytes(original + b"\n")
        with pytest.raises(HarnessUnavailable):
            require_patched_runtime()
        harness = DshHarness(
            dsh_home=tmp_path / "dsh-home",
            workspace=tmp_path / "workspace",
            llm_base_url="http://127.0.0.1:9",
        )
        with pytest.raises(HarnessUnavailable):
            harness.start()
    finally:
        PATCHED_ACP_INDEX.write_bytes(original)
        verify_runtime()
