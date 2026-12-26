"""Profile patch disables the listed built-in tools."""

from __future__ import annotations

from pathlib import Path

from provider_dsh.paths import DISABLED_TOOL_IDS
from provider_dsh.profile import write_profile_patch


def test_profile_patch_disables_builtin_tools(tmp_path: Path) -> None:
    path = write_profile_patch(tmp_path, llm_base_url="http://127.0.0.1:9")
    text = path.read_text(encoding="utf-8")
    for tool_id in DISABLED_TOOL_IDS:
        assert f"- id: {tool_id}" in text
        assert "disabled: true" in text
    assert "baseURL: http://127.0.0.1:9" in text
