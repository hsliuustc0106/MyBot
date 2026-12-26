"""Node download platform mapping for pinned DSH setup."""

from __future__ import annotations

import pytest

from provider_dsh.setup_dsh import node_archive_name, node_platform_id, node_version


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
