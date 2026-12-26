"""Hard-fail gate for code comments in Python and JS/TS sources."""

from __future__ import annotations

import argparse
import io
import re
import sys
import tokenize
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

_DEFAULT_ROOT = Path(__file__).resolve().parents[2]

SOURCE_SUFFIXES: frozenset[str] = frozenset(
    {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"}
)
JSX_SUFFIXES: frozenset[str] = frozenset({".tsx", ".jsx"})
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
FIXTURE_PREFIX = "tools/ci/fixtures/comment_ban/"
_URL_RE = re.compile(r"^https?://[^\s]+$")
_REPO_PATH_RE = re.compile(
    r"^(?P<path>(?:[A-Za-z0-9._-]+/)*[A-Za-z0-9._-]+)"
    r"(?:#(?P<anchor>[^\s#]+)|:(?P<line>[1-9][0-9]*)(?::(?P<column>[1-9][0-9]*))?)?$"
)

_JS_REGEX_PREFIX_CHARS = frozenset("([{,;:?=!~*&|^%<>")
_JS_REGEX_PREFIX_WORDS = frozenset(
    {
        "return",
        "throw",
        "case",
        "else",
        "do",
        "typeof",
        "void",
        "delete",
        "new",
        "in",
        "instanceof",
        "of",
        "yield",
        "await",
        "default",
    }
)
_JS_VALUE_WORDS = frozenset({"this", "true", "false", "null", "undefined", "super"})


@dataclass(frozen=True)
class CommentHit:
    path: str
    line: int
    text: str

    def format(self) -> str:
        snippet = self.text.strip()
        if len(snippet) > 80:
            snippet = snippet[:77] + "..."
        return f"{self.path}:{self.line}: 不允许的代码注释: {snippet}"


def scan_repo(root: Path) -> tuple[CommentHit, ...]:
    resolved = root.resolve()
    hits: list[CommentHit] = []
    for path in iter_source_files(resolved):
        relative = path.resolve().relative_to(resolved).as_posix()
        hits.extend(scan_file(path, relative=relative, repo_root=resolved))
    return tuple(hits)


def iter_source_files(root: Path) -> tuple[Path, ...]:
    found: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in SOURCE_SUFFIXES:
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
) -> tuple[CommentHit, ...]:
    label = relative if relative is not None else path.as_posix()
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return (CommentHit(path=label, line=1, text=f"无法读取文件: {exc}"),)
    suffix = path.suffix.lower()
    if suffix == ".py":
        return scan_python(text, path=label, repo_root=repo_root)
    return scan_js(text, path=label, tsx=suffix in JSX_SUFFIXES, repo_root=repo_root)


def scan_python(
    text: str,
    *,
    path: str,
    repo_root: Path | None = None,
) -> tuple[CommentHit, ...]:
    hits: list[CommentHit] = []
    try:
        tokens = tokenize.generate_tokens(io.StringIO(text).readline)
        for token in tokens:
            if token.type != tokenize.COMMENT:
                continue
            line, column = token.start
            if _is_allowed_shebang(line, column, token.string):
                continue
            if _is_allowed_link_comment(_python_comment_body(token.string), repo_root):
                continue
            hits.append(CommentHit(path=path, line=line, text=token.string))
    except tokenize.TokenError as exc:
        hits.append(CommentHit(path=path, line=1, text=f"无法 tokenize: {exc}"))
    return tuple(hits)


def scan_js(
    text: str,
    *,
    path: str,
    tsx: bool = False,
    repo_root: Path | None = None,
) -> tuple[CommentHit, ...]:
    scanner = _JsScanner(text, path=path, tsx=tsx, repo_root=repo_root)
    return scanner.scan()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.ci.comment_ban",
        description=(
            "扫描仓库中的 Python 与 JS/TS 源文件。"
            "只允许第 1 行 shebang，以及正文仅为外部 URL 或仓库内已存在路径的注释。"
        ),
    )
    parser.add_argument("--root", type=Path, default=_DEFAULT_ROOT, help="仓库根目录")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if not root.exists() or not root.is_dir():
        print(f"comment-ban: root does not exist or is not a directory: {root}", file=sys.stderr)
        return 1
    hits = scan_repo(root)
    if not hits:
        print(f"comment-ban: 通过 ({root})")
        return 0
    print(f"comment-ban: {len(hits)} violation(s) in {root}")
    for hit in hits:
        print(hit.format())
    return 1


def _should_skip(relative: Path) -> bool:
    parts = relative.parts
    if any(part in SKIP_DIR_NAMES or part.lower() == "dsh_home" for part in parts):
        return True
    posix = relative.as_posix()
    return posix.startswith(FIXTURE_PREFIX)


def _is_allowed_shebang(line: int, column: int, text: str) -> bool:
    return line == 1 and column == 0 and text.startswith("#!/")


def _python_comment_body(text: str) -> str:
    if text.startswith("#"):
        return text[1:].strip()
    return text.strip()


def _js_line_comment_body(text: str) -> str:
    if text.startswith("//"):
        return text[2:].strip()
    return text.strip()


def _js_block_comment_body(text: str) -> str:
    body = text
    if body.startswith("/*"):
        body = body[2:]
    if body.endswith("*/"):
        body = body[:-2]
    return body.strip()


def _is_allowed_link_comment(body: str, repo_root: Path | None) -> bool:
    if not body or any(char.isspace() for char in body):
        return False
    if _URL_RE.fullmatch(body) is not None:
        parsed = urlparse(body)
        return parsed.scheme in {"http", "https"} and bool(parsed.netloc)
    if repo_root is None:
        return False
    matched = _REPO_PATH_RE.fullmatch(body)
    if matched is None:
        return False
    relative = matched.group("path")
    if relative.startswith("/") or ".." in Path(relative).parts:
        return False
    target = (repo_root / relative).resolve()
    try:
        target.relative_to(repo_root.resolve())
    except ValueError:
        return False
    return target.is_file()


class _JsScanner:
    def __init__(
        self,
        text: str,
        *,
        path: str,
        tsx: bool,
        repo_root: Path | None,
    ) -> None:
        self._text = text
        self._path = path
        self._tsx = tsx
        self._repo_root = repo_root
        self._index = 0
        self._length = len(text)
        self._hits: list[CommentHit] = []
        self._regex_allowed = True
        self._brace_stack: list[str] = []
        self._pending_block_brace = False

    def scan(self) -> tuple[CommentHit, ...]:
        if self._text.startswith("#!"):
            if self._text.startswith("#!/"):
                self._skip_line()
            else:
                line_end = self._text.find("\n")
                raw = self._text if line_end < 0 else self._text[:line_end]
                self._hits.append(CommentHit(path=self._path, line=1, text=raw))
                self._skip_line()
        while self._index < self._length:
            char = self._text[self._index]
            if char in " \t\r\n\f\v":
                self._index += 1
                continue
            if char == "/" and self._peek(1) == "/":
                self._take_line_comment()
                continue
            if char == "/" and self._peek(1) == "*":
                self._take_block_comment()
                continue
            if char in {"'", '"'}:
                self._take_string(char)
                self._regex_allowed = False
                continue
            if char == "`":
                self._take_template()
                self._regex_allowed = False
                continue
            if char == "/" and self._regex_allowed:
                self._take_regex()
                self._regex_allowed = False
                continue
            if char == "/" and not self._regex_allowed:
                self._index += 1
                if self._peek(0) == "=":
                    self._index += 1
                self._regex_allowed = True
                continue
            if char.isalpha() or char in {"_", "$"}:
                word = self._take_ident()
                if word in _JS_REGEX_PREFIX_WORDS:
                    self._regex_allowed = True
                    self._pending_block_brace = word in {"else", "do"}
                elif word in _JS_VALUE_WORDS:
                    self._regex_allowed = False
                    self._pending_block_brace = False
                else:
                    self._regex_allowed = False
                    self._pending_block_brace = False
                continue
            if char.isdigit():
                self._take_number()
                self._regex_allowed = False
                self._pending_block_brace = False
                continue
            if self._tsx and char == "<" and self._regex_allowed:
                if self._looks_like_tsx_type_params():
                    self._take_punct(char)
                    continue
                self._take_jsx()
                self._regex_allowed = False
                continue
            self._take_punct(char)
        return tuple(self._hits)

    def _take_line_comment(self) -> None:
        start = self._index
        line = self._line_number(start)
        self._index += 2
        while self._index < self._length and self._text[self._index] not in "\n\r":
            self._index += 1
        raw = self._text[start : self._index]
        if _is_allowed_link_comment(_js_line_comment_body(raw), self._repo_root):
            return
        self._hits.append(CommentHit(path=self._path, line=line, text=raw))

    def _take_block_comment(self) -> None:
        start = self._index
        line = self._line_number(start)
        self._index += 2
        while self._index < self._length - 1:
            if self._text[self._index] == "*" and self._text[self._index + 1] == "/":
                self._index += 2
                raw = self._text[start : self._index]
                if not _is_allowed_link_comment(_js_block_comment_body(raw), self._repo_root):
                    self._hits.append(CommentHit(path=self._path, line=line, text=raw))
                return
            self._index += 1
        self._index = self._length
        raw = self._text[start:]
        if not _is_allowed_link_comment(_js_block_comment_body(raw), self._repo_root):
            self._hits.append(CommentHit(path=self._path, line=line, text=raw))

    def _take_string(self, quote: str) -> None:
        self._index += 1
        while self._index < self._length:
            char = self._text[self._index]
            if char == "\\":
                self._index += 2
                continue
            if char == quote:
                self._index += 1
                return
            if char in "\n\r":
                return
            self._index += 1

    def _take_template(self) -> None:
        self._index += 1
        while self._index < self._length:
            char = self._text[self._index]
            if char == "\\":
                self._index += 2
                continue
            if char == "`":
                self._index += 1
                return
            if char == "$" and self._peek(1) == "{":
                self._index += 2
                self._scan_template_expression()
                continue
            self._index += 1

    def _scan_template_expression(self) -> None:
        depth = 1
        previous_regex_allowed = self._regex_allowed
        self._regex_allowed = True
        while self._index < self._length and depth > 0:
            char = self._text[self._index]
            if char in " \t\r\n\f\v":
                self._index += 1
                continue
            if char == "/" and self._peek(1) == "/":
                self._take_line_comment()
                continue
            if char == "/" and self._peek(1) == "*":
                self._take_block_comment()
                continue
            if char in {"'", '"'}:
                self._take_string(char)
                self._regex_allowed = False
                continue
            if char == "`":
                self._take_template()
                self._regex_allowed = False
                continue
            if char == "{":
                depth += 1
                self._index += 1
                self._regex_allowed = True
                continue
            if char == "}":
                depth -= 1
                self._index += 1
                self._regex_allowed = False
                continue
            if char == "/" and self._regex_allowed:
                self._take_regex()
                self._regex_allowed = False
                continue
            if char == "/" and not self._regex_allowed:
                self._index += 1
                self._regex_allowed = True
                continue
            if char.isalpha() or char in {"_", "$"}:
                word = self._take_ident()
                self._regex_allowed = word in _JS_REGEX_PREFIX_WORDS
                continue
            if char.isdigit():
                self._take_number()
                self._regex_allowed = False
                continue
            if char in {"+", "-"}:
                doubled = self._peek(1) == char
                self._regex_allowed = not doubled
                if doubled:
                    self._index += 1
            elif char in _JS_REGEX_PREFIX_CHARS:
                self._regex_allowed = True
            elif char in {")", "]", "."}:
                self._regex_allowed = False
            self._index += 1
        self._regex_allowed = previous_regex_allowed

    def _take_regex(self) -> None:
        self._index += 1
        in_class = False
        while self._index < self._length:
            char = self._text[self._index]
            if char == "\\":
                self._index += 2
                continue
            if char == "[" and not in_class:
                in_class = True
                self._index += 1
                continue
            if char == "]" and in_class:
                in_class = False
                self._index += 1
                continue
            if char == "/" and not in_class:
                self._index += 1
                while self._index < self._length and self._text[self._index].isalpha():
                    self._index += 1
                return
            if char in "\n\r":
                return
            self._index += 1

    def _looks_like_tsx_type_params(self) -> bool:
        index = self._skip_ws_ahead(self._index + 1)
        if self._keyword_ahead(index, "const"):
            index = self._skip_ws_ahead(index + 5)
        ident, index = self._read_ident_ahead(index)
        if not ident:
            return False
        index = self._skip_ws_ahead(index)
        if index >= self._length:
            return False
        if self._text[index] in {",", "="}:
            return True
        return self._keyword_ahead(index, "extends")

    def _skip_ws_ahead(self, index: int) -> int:
        while index < self._length and self._text[index] in " \t\r\n\f\v":
            index += 1
        return index

    def _read_ident_ahead(self, index: int) -> tuple[str, int]:
        if index >= self._length:
            return "", index
        char = self._text[index]
        if not (char.isalpha() or char in {"_", "$"}):
            return "", index
        start = index
        index += 1
        while index < self._length:
            char = self._text[index]
            if char.isalnum() or char in {"_", "$"}:
                index += 1
                continue
            break
        return self._text[start:index], index

    def _keyword_ahead(self, index: int, keyword: str) -> bool:
        end = index + len(keyword)
        if self._text[index:end] != keyword:
            return False
        if end < self._length:
            char = self._text[end]
            if char.isalnum() or char in {"_", "$"}:
                return False
        return True

    def _take_jsx(self) -> None:
        self._index += 1
        while self._index < self._length:
            char = self._text[self._index]
            if char == "/" and self._peek(1) == "/":
                self._take_line_comment()
                continue
            if char == "/" and self._peek(1) == "*":
                self._take_block_comment()
                continue
            if char in {"'", '"'}:
                self._take_string(char)
                continue
            if char == "{":
                self._index += 1
                self._scan_jsx_expression()
                continue
            if char == "<" and self._peek(1) == "/":
                self._index += 2
                while self._index < self._length and self._text[self._index] != ">":
                    self._index += 1
                if self._index < self._length:
                    self._index += 1
                return
            if char == "/" and self._peek(1) == ">":
                self._index += 2
                return
            if char == ">":
                self._index += 1
                self._scan_jsx_children()
                return
            self._index += 1

    def _scan_jsx_children(self) -> None:
        while self._index < self._length:
            char = self._text[self._index]
            if char == "{":
                self._index += 1
                self._scan_jsx_expression()
                continue
            if char == "<" and self._peek(1) == "/":
                self._index += 2
                while self._index < self._length and self._text[self._index] != ">":
                    self._index += 1
                if self._index < self._length:
                    self._index += 1
                return
            if char == "<":
                self._take_jsx()
                continue
            self._index += 1

    def _scan_jsx_expression(self) -> None:
        depth = 1
        previous_regex_allowed = self._regex_allowed
        self._regex_allowed = True
        while self._index < self._length and depth > 0:
            char = self._text[self._index]
            if char in " \t\r\n\f\v":
                self._index += 1
                continue
            if char == "/" and self._peek(1) == "/":
                self._take_line_comment()
                continue
            if char == "/" and self._peek(1) == "*":
                self._take_block_comment()
                continue
            if char in {"'", '"'}:
                self._take_string(char)
                self._regex_allowed = False
                continue
            if char == "`":
                self._take_template()
                self._regex_allowed = False
                continue
            if char == "{":
                depth += 1
                self._index += 1
                self._regex_allowed = True
                continue
            if char == "}":
                depth -= 1
                self._index += 1
                continue
            if self._tsx and char == "<" and self._regex_allowed:
                if self._looks_like_tsx_type_params():
                    self._index += 1
                    self._regex_allowed = True
                    continue
                self._take_jsx()
                self._regex_allowed = False
                continue
            if char == "/" and self._regex_allowed:
                self._take_regex()
                self._regex_allowed = False
                continue
            if char.isalpha() or char in {"_", "$"}:
                word = self._take_ident()
                self._regex_allowed = word in _JS_REGEX_PREFIX_WORDS
                continue
            if char.isdigit():
                self._take_number()
                self._regex_allowed = False
                continue
            if char in {"+", "-"}:
                doubled = self._peek(1) == char
                self._regex_allowed = not doubled
                if doubled:
                    self._index += 1
            elif char in _JS_REGEX_PREFIX_CHARS:
                self._regex_allowed = True
            elif char in {")", "]", "."}:
                self._regex_allowed = False
            self._index += 1
        self._regex_allowed = previous_regex_allowed

    def _take_ident(self) -> str:
        start = self._index
        self._index += 1
        while self._index < self._length:
            char = self._text[self._index]
            if char.isalnum() or char in {"_", "$"}:
                self._index += 1
                continue
            break
        return self._text[start : self._index]

    def _take_number(self) -> None:
        self._index += 1
        while self._index < self._length:
            char = self._text[self._index]
            if char.isalnum() or char in {".", "_"}:
                self._index += 1
                continue
            break

    def _take_punct(self, char: str) -> None:
        if char == "(":
            self._brace_stack.append("paren")
            self._regex_allowed = True
            self._pending_block_brace = False
        elif char == ")":
            if self._brace_stack and self._brace_stack[-1] == "paren":
                self._brace_stack.pop()
            self._regex_allowed = False
            self._pending_block_brace = True
        elif char == "[":
            self._brace_stack.append("bracket")
            self._regex_allowed = True
            self._pending_block_brace = False
        elif char == "]":
            if self._brace_stack and self._brace_stack[-1] == "bracket":
                self._brace_stack.pop()
            self._regex_allowed = False
            self._pending_block_brace = False
        elif char == "{":
            kind = "block" if self._pending_block_brace or self._regex_allowed else "object"
            if self._brace_stack and self._brace_stack[-1] == "paren":
                kind = "object"
            self._brace_stack.append(kind)
            self._regex_allowed = True
            self._pending_block_brace = False
        elif char == "}":
            kind = self._brace_stack.pop() if self._brace_stack else "block"
            self._regex_allowed = kind == "block"
            self._pending_block_brace = kind == "block"
        elif char == ".":
            if self._peek(1) == "." and self._peek(2) == ".":
                self._index += 2
            self._regex_allowed = False
        elif char in {"+", "-"}:
            doubled = self._peek(1) == char
            self._regex_allowed = not doubled
            if doubled:
                self._index += 1
            self._pending_block_brace = False
        elif char in {";", ",", ":"} or char in _JS_REGEX_PREFIX_CHARS:
            self._regex_allowed = True
            self._pending_block_brace = False
        else:
            self._regex_allowed = True
            self._pending_block_brace = False
        self._index += 1

    def _skip_line(self) -> None:
        while self._index < self._length and self._text[self._index] not in "\n\r":
            self._index += 1

    def _peek(self, offset: int) -> str:
        index = self._index + offset
        if 0 <= index < self._length:
            return self._text[index]
        return ""

    def _line_number(self, index: int) -> int:
        return self._text.count("\n", 0, index) + 1


if __name__ == "__main__":
    raise SystemExit(main())
