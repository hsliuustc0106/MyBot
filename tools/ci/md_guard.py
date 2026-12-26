"""Hard-fail gate for Markdown location, links, and line counts."""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse

_DEFAULT_ROOT = Path(__file__).resolve().parents[2]

SKIP_DIR_NAMES: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        ".ruff_cache",
        ".pytest_cache",
        ".mypy_cache",
        ".pyright",
        ".uv",
        ".cache",
        "htmlcov",
        "__pycache__",
        "node_modules",
        "dist",
        "build",
        "coverage",
        "DSH_HOME",
        ".dsh",
        "dsh-home",
    }
)
ALLOWED_ROOT_FILES: frozenset[str] = frozenset({"README.md", "AGENTS.md", "CONTRIBUTING.md"})
ALLOWED_DIR_PREFIXES: tuple[str, ...] = (
    "docs/adr/",
    "docs/design/",
    "docs/features/",
    "docs/protocols/",
)
ROOT_LINE_CAP = 150
PROTOCOL_LINE_CAP = 200
LONG_DOC_LINE_CAP = 300
_EXTERNAL_SCHEMES = frozenset({"http", "https", "mailto"})


@dataclass(frozen=True)
class MdHit:
    path: str
    line: int
    rule: str
    detail: str

    def format(self) -> str:
        return f"{self.path}:{self.line}: {self.rule}: {self.detail}"


def scan_repo(root: Path) -> tuple[MdHit, ...]:
    resolved = root.resolve()
    hits: list[MdHit] = []
    for path in iter_markdown_files(resolved):
        relative = path.resolve().relative_to(resolved).as_posix()
        hits.extend(scan_file(path, relative=relative, repo_root=resolved))
    return tuple(hits)


def iter_markdown_files(root: Path) -> tuple[Path, ...]:
    found: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() != ".md":
            continue
        try:
            relative = path.resolve().relative_to(root.resolve())
        except ValueError:
            continue
        if _should_skip(relative):
            continue
        found.append(path)
    return tuple(found)


def scan_file(
    path: Path,
    *,
    relative: str | None = None,
    repo_root: Path | None = None,
) -> tuple[MdHit, ...]:
    label = relative if relative is not None else path.as_posix()
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return (MdHit(path=label, line=1, rule="unreadable", detail=f"无法读取文件: {exc}"),)
    hits: list[MdHit] = []
    if not _is_allowed_location(label):
        hits.append(
            MdHit(
                path=label,
                line=1,
                rule="location",
                detail="Markdown 文件不在允许的路径",
            )
        )
    line_count = len(text.splitlines())
    cap = _line_cap(label)
    if cap is not None and line_count > cap:
        hits.append(
            MdHit(
                path=label,
                line=cap + 1,
                rule="line-cap",
                detail=f"超过 {cap} 行上限（实际 {line_count} 行）",
            )
        )
    root = repo_root.resolve() if repo_root is not None else path.parent.resolve()
    hits.extend(_check_links(text, source=path, label=label, repo_root=root))
    return tuple(hits)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.ci.md_guard",
        description=(
            "扫描仓库中的 Markdown。"
            "只允许约定路径，相对链接必须落在仓库内且目标存在，并执行分行数上限。"
        ),
    )
    parser.add_argument("--root", type=Path, default=_DEFAULT_ROOT, help="仓库根目录")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if not root.exists() or not root.is_dir():
        print(f"md-guard: root does not exist or is not a directory: {root}", file=sys.stderr)
        return 1
    hits = scan_repo(root)
    if not hits:
        print(f"md-guard: 通过 ({root})")
        return 0
    print(f"md-guard: {len(hits)} violation(s) in {root}")
    for hit in hits:
        print(hit.format())
    return 1


def _should_skip(relative: Path) -> bool:
    parts = relative.parts
    return any(part in SKIP_DIR_NAMES or part.lower() == "dsh_home" for part in parts)


def _is_allowed_location(relative: str) -> bool:
    if "/" not in relative:
        return relative in ALLOWED_ROOT_FILES
    return any(relative.startswith(prefix) for prefix in ALLOWED_DIR_PREFIXES)


def _line_cap(relative: str) -> int | None:
    if "/" not in relative:
        return ROOT_LINE_CAP
    if relative.startswith("docs/protocols/"):
        return PROTOCOL_LINE_CAP
    if relative.startswith(("docs/adr/", "docs/design/", "docs/features/")):
        return LONG_DOC_LINE_CAP
    return None


def _check_links(
    text: str,
    *,
    source: Path,
    label: str,
    repo_root: Path,
) -> tuple[MdHit, ...]:
    hits: list[MdHit] = []
    masked = _mask_code(text)
    for line, target in _iter_markdown_links(masked):
        problem = _link_problem(target, source=source, repo_root=repo_root)
        if problem is None:
            continue
        hits.append(MdHit(path=label, line=line, rule="link", detail=problem))
    return tuple(hits)


def _mask_code(text: str) -> str:
    chars = list(text)
    index = 0
    length = len(text)
    while index < length:
        if _at_line_start(text, index):
            fence = _fence_at(text, index)
            if fence is not None:
                marker, fence_len, after = fence
                end = _find_closing_fence(text, after, marker, fence_len)
                _blank(chars, index, end)
                index = end
                continue
        if text[index] == "`":
            ticks = _tick_run(text, index)
            close = _find_closing_ticks(text, index + ticks, ticks)
            if close is not None:
                _blank(chars, index, close + ticks)
                index = close + ticks
                continue
            index += ticks
            continue
        index += 1
    return "".join(chars)


def _iter_markdown_links(text: str) -> tuple[tuple[int, str], ...]:
    found: list[tuple[int, str]] = []
    index = 0
    length = len(text)
    while index < length:
        start = index
        if text[index] == "!" and index + 1 < length and text[index + 1] == "[":
            index += 1
        if text[index] != "[":
            index = start + 1
            continue
        label_end = _find_label_end(text, index)
        if label_end is None or label_end + 1 >= length or text[label_end + 1] != "(":
            index = start + 1
            continue
        dest_start = label_end + 2
        parsed = _parse_destination(text, dest_start)
        if parsed is None:
            index = start + 1
            continue
        target, dest_end = parsed
        found.append((_line_number(text, start), target))
        index = dest_end
    return tuple(found)


def _link_problem(target: str, *, source: Path, repo_root: Path) -> str | None:
    raw = target.strip()
    if not raw or raw.startswith("#"):
        return None
    parsed = urlparse(raw)
    if parsed.scheme.lower() in _EXTERNAL_SCHEMES:
        return None
    path_part = unquote(parsed.path)
    if parsed.scheme and not path_part:
        return None
    if not path_part:
        return None
    if path_part.startswith("/") or Path(path_part).is_absolute():
        return f"相对链接不得使用绝对路径: {raw}"
    candidate = (source.parent / path_part).resolve()
    try:
        candidate.relative_to(repo_root.resolve())
    except ValueError:
        return f"相对链接逃出仓库根: {raw}"
    if candidate.exists():
        return None
    return f"相对链接目标不存在: {raw}"


def _parse_destination(text: str, start: int) -> tuple[str, int] | None:
    index = start
    length = len(text)
    while index < length and text[index] in " \t":
        index += 1
    if index >= length:
        return None
    if text[index] == "<":
        close = text.find(">", index + 1)
        if close < 0:
            return None
        target = text[index + 1 : close]
        index = close + 1
    else:
        begin = index
        depth = 0
        while index < length:
            char = text[index]
            if char == "(":
                depth += 1
            elif char == ")":
                if depth == 0:
                    break
                depth -= 1
            elif char in " \t\n\r" and depth == 0:
                break
            index += 1
        target = text[begin:index]
    while index < length and text[index] in " \t":
        index += 1
    if index < length and text[index] in {'"', "'"}:
        quote = text[index]
        index += 1
        while index < length and text[index] != quote:
            index += 1
        if index < length:
            index += 1
        while index < length and text[index] in " \t":
            index += 1
    if index >= length or text[index] != ")":
        return None
    return target, index + 1


def _find_label_end(text: str, start: int) -> int | None:
    index = start + 1
    depth = 1
    length = len(text)
    while index < length:
        char = text[index]
        if char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                return index
        elif char == "\n":
            return None
        index += 1
    return None


def _at_line_start(text: str, index: int) -> bool:
    return index == 0 or text[index - 1] == "\n"


def _fence_at(text: str, index: int) -> tuple[str, int, int] | None:
    cursor = index
    spaces = 0
    while cursor < len(text) and text[cursor] == " " and spaces < 3:
        cursor += 1
        spaces += 1
    if cursor >= len(text) or text[cursor] not in {"`", "~"}:
        return None
    marker = text[cursor]
    run = _run_of(text, cursor, marker)
    if run < 3:
        return None
    return marker, run, cursor + run


def _find_closing_fence(text: str, start: int, marker: str, fence_len: int) -> int:
    index = start
    length = len(text)
    while index < length:
        newline = text.find("\n", index)
        line_end = length if newline < 0 else newline
        line = text[index:line_end]
        stripped = line.lstrip(" ")
        indent = len(line) - len(stripped)
        if indent <= 3 and stripped.startswith(marker * fence_len):
            rest = stripped[fence_len:]
            if rest.strip(" \t") == "" or set(rest.strip()) <= {marker}:
                return length if newline < 0 else newline + 1
        if newline < 0:
            return length
        index = newline + 1
    return length


def _tick_run(text: str, index: int) -> int:
    return _run_of(text, index, "`")


def _find_closing_ticks(text: str, start: int, ticks: int) -> int | None:
    index = start
    length = len(text)
    while index < length:
        if text[index] == "`":
            run = _tick_run(text, index)
            if run == ticks:
                return index
            index += run
            continue
        index += 1
    return None


def _run_of(text: str, index: int, char: str) -> int:
    cursor = index
    while cursor < len(text) and text[cursor] == char:
        cursor += 1
    return cursor - index


def _blank(chars: list[str], start: int, end: int) -> None:
    for index in range(start, min(end, len(chars))):
        if chars[index] != "\n":
            chars[index] = " "


def _line_number(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


if __name__ == "__main__":
    raise SystemExit(main())
