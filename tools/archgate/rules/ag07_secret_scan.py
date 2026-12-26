"""AG-07: repository files must not contain secrets, tokens, or personal DSH paths."""

from __future__ import annotations

import re
from pathlib import Path

from tools.archgate.discover import iter_repo_files
from tools.archgate.models import RepoContext, Violation
from tools.archgate.paths import posix_relative

_MAX_SCAN_BYTES = 1_048_576


def _private_key_pattern() -> re.Pattern[str]:
    begin = "-" * 5 + "BEGIN "
    end = "PRIVATE" + " KEY" + "-" * 5
    return re.compile(re.escape(begin) + r"[A-Z0-9 ]*" + re.escape(end))


def _github_token_pattern() -> re.Pattern[str]:
    classic = "gh" + "[pousr]_" + r"[A-Za-z0-9]{20,}"
    fine_grained = "github" + "_pat_" + r"[A-Za-z0-9_]{20,}"
    return re.compile(rf"(?:{classic}|{fine_grained})")


def _aws_access_key_pattern() -> re.Pattern[str]:
    return re.compile("AKIA" + r"[0-9A-Z]{16}")


def _model_api_key_pattern() -> re.Pattern[str]:
    anthropic = "sk-" + "ant-" + r"[A-Za-z0-9_-]{16,}"
    generic = "sk-" + r"(?:proj-|svcacct-)?" + r"[A-Za-z0-9_-]{20,}"
    return re.compile(rf"(?:{anthropic}|{generic})")


def _slack_token_pattern() -> re.Pattern[str]:
    return re.compile("xox" + r"[baprs]-" + r"[A-Za-z0-9-]{10,}")


def _personal_dsh_path_pattern() -> re.Pattern[str]:
    home = r"(?:/Users/|/home/|[A-Za-z]:[\\/]Users[\\/]|~[/\\])"
    tail = r"[^\s\"']{0,240}"
    dsh = r"(?:DSH_HOME|\.dsh|dsh-home)"
    log = r"[^\s\"']+\.log\b"
    return re.compile(rf"{home}{tail}(?:{dsh}|{log})", re.IGNORECASE)


_SCANNERS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("私钥头", _private_key_pattern()),
    ("GitHub 令牌", _github_token_pattern()),
    ("AWS 访问密钥", _aws_access_key_pattern()),
    ("模型 API 密钥", _model_api_key_pattern()),
    ("Slack 令牌", _slack_token_pattern()),
    ("个人 DSH_HOME 或日志路径", _personal_dsh_path_pattern()),
)


def check_ag07(context: RepoContext) -> list[Violation]:
    violations: list[Violation] = []
    for path in _ag07_files(context):
        relative = posix_relative(context.root, path)
        text, error = _read_scan_text(path)
        if error is not None:
            violations.append(Violation(rule_id="AG-07", path=relative, message=error))
            continue
        if text is None:
            continue
        for label, pattern in _SCANNERS:
            if pattern.search(text) is not None:
                violations.append(
                    Violation(
                        rule_id="AG-07",
                        path=relative,
                        message=f"发现疑似{label}",
                    )
                )
    return violations


def _ag07_files(context: RepoContext) -> tuple[Path, ...]:
    return iter_repo_files(context.root, skip_fixture_tree=False)


def _read_scan_text(path: Path) -> tuple[str | None, str | None]:
    try:
        size = path.stat().st_size
    except OSError as exc:
        return None, f"无法读取文件: {exc}"
    if size > _MAX_SCAN_BYTES:
        return None, None
    try:
        payload = path.read_bytes()
    except OSError as exc:
        return None, f"无法读取文件: {exc}"
    if b"\0" in payload:
        return None, None
    return payload.decode("utf-8", errors="replace"), None
