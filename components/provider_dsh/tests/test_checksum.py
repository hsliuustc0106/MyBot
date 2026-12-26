"""Checksum and version verification for the pinned DSH runtime."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from harness.api import HarnessUnavailable
from provider_dsh.paths import (
    CHECKSUM_PATH,
    DSH_PACKAGE_JSON,
    PATCHED_ACP_INDEX,
    PINNED_DSH_VERSION,
)
from provider_dsh.setup_dsh import installed_dsh_version, sha256_file, verify_runtime
from provider_dsh.verify import require_patched_runtime


def _copy_runtime_slice(tmp_path: Path) -> Path:
    root = tmp_path / "runtime"
    package_json = root / "node_modules" / "@deepseek-ai" / "dsh" / "package.json"
    patched = root / "node_modules" / "@deepseek-ai" / "dsh-acp" / "lib" / "index.js"
    package_json.parent.mkdir(parents=True)
    patched.parent.mkdir(parents=True)
    shutil.copy2(DSH_PACKAGE_JSON, package_json)
    shutil.copy2(PATCHED_ACP_INDEX, patched)
    shutil.copy2(CHECKSUM_PATH, root / "checksums.json")
    return root


@pytest.mark.usefixtures("patched_runtime")
def test_installed_runtime_matches_pinned_version_and_checksum() -> None:
    assert installed_dsh_version() == PINNED_DSH_VERSION
    verify_runtime()
    require_patched_runtime()


@pytest.mark.usefixtures("patched_runtime")
def test_tampered_copy_fails_verification(tmp_path: Path) -> None:
    root = _copy_runtime_slice(tmp_path)
    patched = root / "node_modules" / "@deepseek-ai" / "dsh-acp" / "lib" / "index.js"
    patched.write_bytes(patched.read_bytes() + b"\n")
    with pytest.raises(RuntimeError, match="checksum mismatch"):
        verify_runtime(root)
    verify_runtime()


@pytest.mark.usefixtures("patched_runtime")
def test_version_mismatch_fails_verification(tmp_path: Path) -> None:
    root = _copy_runtime_slice(tmp_path)
    package_json = root / "node_modules" / "@deepseek-ai" / "dsh" / "package.json"
    payload = json.loads(package_json.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    payload["version"] = "0.0.0"
    package_json.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(RuntimeError, match="version mismatch"):
        verify_runtime(root)
    verify_runtime()


@pytest.mark.usefixtures("patched_runtime")
def test_unpatched_copy_fails_verification(tmp_path: Path) -> None:
    root = _copy_runtime_slice(tmp_path)
    patched = root / "node_modules" / "@deepseek-ai" / "dsh-acp" / "lib" / "index.js"
    patched.write_text("export const unpatched = true;\n", encoding="utf-8")
    relative = patched.relative_to(root).as_posix()
    checksums = {
        "dsh": PINNED_DSH_VERSION,
        "files": {relative: sha256_file(patched)},
    }
    (root / "checksums.json").write_text(json.dumps(checksums), encoding="utf-8")
    with pytest.raises(RuntimeError, match="patch missing"):
        verify_runtime(root)
    verify_runtime()


def test_require_patched_runtime_maps_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom() -> None:
        raise RuntimeError("dsh patch checksum mismatch")

    monkeypatch.setattr("provider_dsh.verify.verify_runtime", _boom)
    with pytest.raises(HarnessUnavailable):
        require_patched_runtime()
