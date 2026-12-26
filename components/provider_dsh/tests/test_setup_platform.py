"""Node download platform mapping for pinned DSH setup."""

from __future__ import annotations

import tarfile
from pathlib import Path

import pytest

from provider_dsh import setup_dsh
from provider_dsh.setup_dsh import (
    download_node,
    node_archive_name,
    node_platform_id,
    node_version,
    pinned_node_sha256,
)


@pytest.mark.parametrize(
    ("system", "machine", "platform_id", "archive"),
    [
        ("Darwin", "arm64", "darwin-arm64", "node-v24.22.3-darwin-arm64.tar.gz"),
        ("Darwin", "x86_64", "darwin-x64", "node-v24.22.3-darwin-x64.tar.gz"),
        ("Linux", "x86_64", "linux-x64", "node-v24.22.3-linux-x64.tar.xz"),
        ("Linux", "aarch64", "linux-arm64", "node-v24.22.3-linux-arm64.tar.xz"),
    ],
)
def test_node_platform_mapping(system: str, machine: str, platform_id: str, archive: str) -> None:
    assert node_platform_id(system, machine) == platform_id
    assert node_archive_name(platform_id) == archive


def test_unsupported_platform_raises() -> None:
    with pytest.raises(RuntimeError, match="unsupported Node platform"):
        node_platform_id("Windows", "AMD64")


def test_node_version_missing_binary_returns_none() -> None:
    assert node_version("/no/such/mybot-node-binary") is None


def test_pinned_node_sha256_covers_supported_archives() -> None:
    expected = {
        "node-v24.22.3-darwin-arm64.tar.gz",
        "node-v24.22.3-darwin-x64.tar.gz",
        "node-v24.22.3-linux-x64.tar.xz",
        "node-v24.22.3-linux-arm64.tar.xz",
    }
    pinned = pinned_node_sha256()
    assert set(pinned) == expected
    for digest in pinned.values():
        assert len(digest) == 64
        assert all(char in "0123456789abcdef" for char in digest)


def test_tampered_node_archive_is_rejected_before_extract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(setup_dsh.platform, "system", lambda: "Linux")
    monkeypatch.setattr(setup_dsh.platform, "machine", lambda: "x86_64")
    archive = tmp_path / "node-v24.22.3-linux-x64.tar.xz"
    archive.write_bytes(b"tampered-node-archive")

    def _forbid_extract(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("tampered archive must not be extracted")

    monkeypatch.setattr(tarfile, "open", _forbid_extract)
    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        download_node(tmp_path)
    assert not archive.exists()
    assert not (tmp_path / "node-v24.22.3-linux-x64").exists()
