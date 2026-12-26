"""Write the ACP profile patch that locks the model tool surface."""

from __future__ import annotations

from pathlib import Path

from provider_dsh.paths import DISABLED_TOOL_IDS


def write_profile_patch(dsh_home: Path, *, llm_base_url: str) -> Path:
    profile_dir = dsh_home / "profiles" / "acp"
    profile_dir.mkdir(parents=True, exist_ok=True)
    lines = [
        "# MyBot tool-surface lockdown and Messages mock endpoint.",
    ]
    for tool_id in DISABLED_TOOL_IDS:
        lines.append(f"- id: {tool_id}")
        lines.append("  disabled: true")
        lines.append("")
    lines.extend(
        [
            "- id: llm-deepseek",
            "  config:",
            f"    baseURL: {llm_base_url}",
            "    apiKeyEnv: DEEPSEEK_API_KEY",
            "",
        ]
    )
    patch_path = profile_dir / "cordis.patch.yml"
    patch_path.write_text("\n".join(lines), encoding="utf-8")
    return patch_path
