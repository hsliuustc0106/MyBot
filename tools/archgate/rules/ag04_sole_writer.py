"""AG-04: declared sole-writer state may only be written by that component.

S0 scans SQL files to verify the rule. On the real repository the scan is
limited to ``components/``; fixture trees are checked when they are the scan
root.
"""

from __future__ import annotations

import re
from pathlib import Path

from tools.archgate.models import Component, RepoContext, Violation
from tools.archgate.paths import is_under, posix_relative

_SQL_IDENT = (
    r'(?:"(?:[^"]|"")+"|`[^`]+`|\[[^\]]+\]|[A-Za-z_][\w$]*)'
)
_SQL_TABLE = rf"(?:{_SQL_IDENT}\s*\.\s*)?({_SQL_IDENT})"
_SQL_CONFLICT = r"(?:\s+OR\s+(?:REPLACE|IGNORE|ABORT|FAIL|ROLLBACK))?"
_WRITE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(rf"\bINSERT{_SQL_CONFLICT}\s+INTO\s+{_SQL_TABLE}", re.IGNORECASE),
    re.compile(rf"\bREPLACE{_SQL_CONFLICT}\s+INTO\s+{_SQL_TABLE}", re.IGNORECASE),
    re.compile(rf"\bUPDATE{_SQL_CONFLICT}\s+{_SQL_TABLE}", re.IGNORECASE),
    re.compile(rf"\bDELETE\s+FROM\s+{_SQL_TABLE}", re.IGNORECASE),
    re.compile(
        rf"\bCREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?{_SQL_TABLE}",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\bDROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?{_SQL_TABLE}",
        re.IGNORECASE,
    ),
    re.compile(rf"\bALTER\s+TABLE\s+{_SQL_TABLE}", re.IGNORECASE),
    re.compile(rf"\bTRUNCATE\s+(?:TABLE\s+)?{_SQL_TABLE}", re.IGNORECASE),
)


def check_ag04(context: RepoContext) -> list[Violation]:
    violations: list[Violation] = []
    owners: dict[str, Component] = {}
    for component in context.components:
        if component.manifest is None:
            continue
        relative = posix_relative(context.root, component.directory)
        for state_name in component.manifest.sole_writer:
            previous = owners.get(state_name)
            if previous is not None and previous.manifest is not None:
                violations.append(
                    Violation(
                        rule_id="AG-04",
                        path=relative,
                        message=(
                            f"状态 {state_name!r} 已被 {previous.manifest.name} 声明为唯一写者"
                        ),
                    )
                )
            else:
                owners[state_name] = component

    for path in _sql_files(context):
        owner_component = _component_for_path(context, path)
        relative = posix_relative(context.root, path)
        text = path.read_text(encoding="utf-8")
        for state_name in _written_states(text):
            declared = owners.get(state_name)
            if declared is None:
                declared = owners.get(state_name.split(".")[-1])
            if declared is None or declared.manifest is None:
                continue
            if owner_component is declared:
                continue
            writer = (
                owner_component.manifest.name
                if owner_component is not None and owner_component.manifest is not None
                else relative
            )
            violations.append(
                Violation(
                    rule_id="AG-04",
                    path=relative,
                    message=(
                        f"{writer} 写入了状态 {state_name!r}，"
                        f"唯一写者是 {declared.manifest.name}"
                    ),
                )
            )
    return violations


def _sql_files(context: RepoContext) -> tuple[Path, ...]:
    components_dir = context.root / "components"
    matched: list[Path] = []
    for path in context.files:
        if path.suffix.lower() != ".sql":
            continue
        if components_dir.is_dir() and is_under(path, components_dir):
            matched.append(path)
            continue
        # Fixture roots are scanned in full so AG-04 can be verified before
        # real components exist. The live repository only scans components/.
        if not context.skip_fixture_tree:
            matched.append(path)
    return tuple(matched)


def _component_for_path(context: RepoContext, path: Path) -> Component | None:
    for component in context.components:
        if is_under(path, component.directory):
            return component
    return None


def _written_states(sql: str) -> tuple[str, ...]:
    found: list[str] = []
    stripped = _strip_sql_comments(sql)
    for pattern in _WRITE_PATTERNS:
        for match in pattern.finditer(stripped):
            found.append(_normalize_sql_ident(match.group(1)))
    return tuple(found)


def _normalize_sql_ident(raw: str) -> str:
    ident = raw.strip()
    if len(ident) >= 2 and ident[0] == ident[-1] and ident[0] in {'"', "`"}:
        quote = ident[0]
        inner = ident[1:-1]
        if quote == '"':
            inner = inner.replace('""', '"')
        return inner
    if len(ident) >= 2 and ident[0] == "[" and ident[-1] == "]":
        return ident[1:-1]
    return ident


def _strip_sql_comments(sql: str) -> str:
    without_block = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    return re.sub(r"--.*?$", " ", without_block, flags=re.MULTILINE)
