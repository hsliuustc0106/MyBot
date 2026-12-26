"""Filesystem locations for the pinned DSH runtime and patch manifest."""

from __future__ import annotations

from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
RUNTIME_DIR = PACKAGE_DIR / "runtime"
PATCH_DIR = RUNTIME_DIR / "patches"
CHECKSUM_PATH = RUNTIME_DIR / "checksums.json"
DSH_PACKAGE_JSON = RUNTIME_DIR / "node_modules" / "@deepseek-ai" / "dsh" / "package.json"
PATCHED_ACP_INDEX = RUNTIME_DIR / "node_modules" / "@deepseek-ai" / "dsh-acp" / "lib" / "index.js"
DSH_BIN = RUNTIME_DIR / "node_modules" / ".bin" / "dsh"
PINNED_DSH_VERSION = "0.4.0-alpha.1"
MIN_NODE_VERSION = (24, 22, 3)
PATCH_FILES = (
    PATCH_DIR / "0001-a-persist-before-end-turn.diff",
    PATCH_DIR / "0001-b-session-already-owned.diff",
)
DISABLED_TOOL_IDS = (
    "tool-bash",
    "tool-pwsh",
    "tool-jobs",
    "tool-fs",
    "tool-fs-search",
    "tool-skill",
    "tool-plugin-manager",
    "tool-agent-team",
    "tool-web",
    "tool-goal",
    "tool-todo",
    "tool-subagent",
    "tool-subagent-fork",
    "tool-subagent-control",
    "mcp-resources",
)
