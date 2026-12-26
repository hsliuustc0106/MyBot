"""Hard-fail gate for Python import layering and TypeScript import boundaries."""

from __future__ import annotations

import argparse
import ast
import sys
from dataclasses import dataclass
from pathlib import Path

_DEFAULT_ROOT = Path(__file__).resolve().parents[2]

PY_SUFFIXES: frozenset[str] = frozenset({".py"})
JS_SUFFIXES: frozenset[str] = frozenset(
    {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"}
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
FIXTURE_PREFIXES: tuple[str, ...] = (
    "tools/archgate/fixtures/",
    "tools/ci/fixtures/",
)
WEB_UI_PREFIX = "components/" + "web_ui/"
WEB_UI_SRC_PREFIX = "components/" + "web_ui/src/"
TESTING_WEB_UI_PREFIX = "testing/web_ui/"
CONTRACT_TS_PREFIX = "contracts/generated/ts/"
MYBOT_RUNTIME_API = "components." + "runtime.api"
DYNAMIC_CALL_NAMES: frozenset[str] = frozenset(
    {"__import__", "import_module", "spec_from_file_location", "exec_module"}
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
_JS_IMPORT_WORDS = frozenset({"import", "export", "require"})


@dataclass(frozen=True)
class ImportHit:
    path: str
    line: int
    rule: str
    detail: str

    def format(self) -> str:
        return f"{self.path}:{self.line}: {self.rule}: {self.detail}"


def scan_repo(root: Path) -> tuple[ImportHit, ...]:
    resolved = root.resolve()
    hits: list[ImportHit] = []
    component_names = _component_names(resolved)
    stdlib = frozenset(sys.stdlib_module_names) | {"__future__"}
    for path in iter_source_files(resolved):
        relative = path.resolve().relative_to(resolved).as_posix()
        hits.extend(
            scan_file(
                path,
                relative=relative,
                repo_root=resolved,
                component_names=component_names,
                stdlib=stdlib,
            )
        )
    return tuple(hits)


def iter_source_files(root: Path) -> tuple[Path, ...]:
    found: list[Path] = []
    suffixes = PY_SUFFIXES | JS_SUFFIXES
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in suffixes:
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
    component_names: frozenset[str] | None = None,
    stdlib: frozenset[str] | None = None,
) -> tuple[ImportHit, ...]:
    label = relative if relative is not None else path.as_posix()
    root = repo_root.resolve() if repo_root is not None else path.parent.resolve()
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return (ImportHit(path=label, line=1, rule="unreadable", detail=f"无法读取文件: {exc}"),)
    suffix = path.suffix.lower()
    if suffix == ".py":
        names = component_names if component_names is not None else _component_names(root)
        std = stdlib if stdlib is not None else frozenset(sys.stdlib_module_names) | {"__future__"}
        return scan_python(
            text,
            path=label,
            repo_root=root,
            component_names=names,
            stdlib=std,
        )
    if suffix in JS_SUFFIXES and (
        label.startswith(WEB_UI_PREFIX) or label.startswith(TESTING_WEB_UI_PREFIX)
    ):
        return scan_js(
            text,
            path=label,
            source=path,
            repo_root=root,
            tsx=suffix in JSX_SUFFIXES,
        )
    return ()


def scan_python(
    text: str,
    *,
    path: str,
    repo_root: Path,
    component_names: frozenset[str],
    stdlib: frozenset[str],
) -> tuple[ImportHit, ...]:
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        line = exc.lineno if isinstance(exc.lineno, int) and exc.lineno > 0 else 1
        return (ImportHit(path=path, line=line, rule="syntax", detail="无法解析 Python 文件"),)
    hits: list[ImportHit] = []
    layer = _python_layer(path)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                hits.extend(
                    _check_python_module(
                        alias.name,
                        path=path,
                        line=node.lineno,
                        layer=layer,
                        component_names=component_names,
                        stdlib=stdlib,
                    )
                )
        elif isinstance(node, ast.ImportFrom):
            module = _from_module(node)
            if module is None:
                continue
            hits.extend(
                _check_python_module(
                    module,
                    path=path,
                    line=node.lineno,
                    layer=layer,
                    component_names=component_names,
                    stdlib=stdlib,
                    imported_names=tuple(alias.name for alias in node.names),
                )
            )
        if layer in {"components", "mybot"}:
            hits.extend(_dynamic_hits(node, path=path))
    return tuple(hits)


def scan_js(
    text: str,
    *,
    path: str,
    source: Path,
    repo_root: Path,
    tsx: bool = False,
) -> tuple[ImportHit, ...]:
    specs = _JsImportScanner(text, tsx=tsx).scan()
    hits: list[ImportHit] = []
    for spec, line in specs:
        hits.extend(
            _check_js_spec(
                spec,
                line=line,
                path=path,
                source=source,
                repo_root=repo_root,
            )
        )
    return tuple(hits)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.ci.import_guard",
        description=("扫描 Python 导入分层、生产代码动态导入，以及 web_ui TypeScript 导入边界。"),
    )
    parser.add_argument("--root", type=Path, default=_DEFAULT_ROOT, help="仓库根目录")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if not root.exists() or not root.is_dir():
        print(f"import-guard: root does not exist or is not a directory: {root}", file=sys.stderr)
        return 1
    hits = scan_repo(root)
    if not hits:
        print(f"import-guard: 通过 ({root})")
        return 0
    print(f"import-guard: {len(hits)} violation(s) in {root}")
    for hit in hits:
        print(hit.format())
    return 1


def _should_skip(relative: Path) -> bool:
    parts = relative.parts
    if any(part in SKIP_DIR_NAMES or part.lower() == "dsh_home" for part in parts):
        return True
    posix = relative.as_posix()
    return any(posix.startswith(prefix) for prefix in FIXTURE_PREFIXES)


def _component_names(root: Path) -> frozenset[str]:
    directory = root / "components"
    if not directory.is_dir():
        return frozenset()
    names = {
        path.name
        for path in directory.iterdir()
        if path.is_dir() and path.name not in SKIP_DIR_NAMES
    }
    return frozenset(names)


def _python_layer(path: str) -> str | None:
    if path == "mybot" or path.startswith("mybot/"):
        return "mybot"
    if path.startswith("components/"):
        return "components"
    if path.startswith("tools/"):
        return "tools"
    return None


def _is_component_test(path: str) -> bool:
    return path.startswith("components/") and "/tests/" in path


def _from_module(node: ast.ImportFrom) -> str | None:
    if node.level and not node.module:
        return None
    if node.level:
        return None
    return node.module


def _top(module: str) -> str:
    return module.split(".", 1)[0]


def _check_python_module(
    module: str,
    *,
    path: str,
    line: int,
    layer: str | None,
    component_names: frozenset[str],
    stdlib: frozenset[str],
    imported_names: tuple[str, ...] = (),
) -> tuple[ImportHit, ...]:
    if layer is None:
        return ()
    top = _top(module)
    if layer == "components" and not _is_component_test(path):
        if top in {"testing", "tools"}:
            return (
                ImportHit(
                    path=path,
                    line=line,
                    rule="layer-components",
                    detail=f"components/ 不得导入 {module}",
                ),
            )
        return ()
    if layer == "components":
        if top == "tools":
            return (
                ImportHit(
                    path=path,
                    line=line,
                    rule="layer-components",
                    detail=f"components/ 不得导入 {module}",
                ),
            )
        return ()
    if layer == "mybot":
        if _mybot_allows(
            module,
            imported_names=imported_names,
            stdlib=stdlib,
            component_names=component_names,
        ):
            return ()
        return (
            ImportHit(
                path=path,
                line=line,
                rule="layer-mybot",
                detail=f"mybot/ 只能导入 mybot.*、标准库、第三方与 {MYBOT_RUNTIME_API}",
            ),
        )
    if layer == "tools":
        if top in {"components", "mybot"} or top in component_names:
            return (
                ImportHit(
                    path=path,
                    line=line,
                    rule="layer-tools",
                    detail=f"tools/ 不得导入业务组件 {module}",
                ),
            )
        return ()
    return ()


def _mybot_allows(
    module: str,
    *,
    imported_names: tuple[str, ...],
    stdlib: frozenset[str],
    component_names: frozenset[str],
) -> bool:
    if module == "mybot" or module.startswith("mybot."):
        return True
    if module == MYBOT_RUNTIME_API or module.startswith(f"{MYBOT_RUNTIME_API}."):
        return True
    if module == "components.runtime" and imported_names == ("api",):
        return True
    top = _top(module)
    if top in {"testing", "tools", "components", "mybot"}:
        return False
    if top in component_names:
        return False
    if top in stdlib:
        return True
    return True


def _dynamic_hits(node: ast.AST, *, path: str) -> tuple[ImportHit, ...]:
    hits: list[ImportHit] = []
    if isinstance(node, ast.ImportFrom) and node.module in {"importlib", "importlib.util"}:
        for alias in node.names:
            if alias.name in {"import_module", "spec_from_file_location"}:
                hits.append(
                    ImportHit(
                        path=path,
                        line=node.lineno,
                        rule="dynamic-import",
                        detail=f"禁止动态导入 {alias.name}",
                    )
                )
    if isinstance(node, ast.Call):
        name = _call_name(node.func)
        if name in DYNAMIC_CALL_NAMES:
            hits.append(
                ImportHit(
                    path=path,
                    line=node.lineno,
                    rule="dynamic-import",
                    detail=f"禁止动态导入 {name}",
                )
            )
    return tuple(hits)


def _call_name(func: ast.expr) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _check_js_spec(
    spec: str,
    *,
    line: int,
    path: str,
    source: Path,
    repo_root: Path,
) -> tuple[ImportHit, ...]:
    if not spec or spec.startswith(("http://", "https://", "node:", "data:")):
        return ()
    if not spec.startswith((".", "/")):
        return ()
    resolved = _resolve_js_target(source, spec)
    try:
        relative = resolved.relative_to(repo_root.resolve())
    except ValueError:
        return (
            ImportHit(
                path=path,
                line=line,
                rule="ts-escape",
                detail=f"导入逃出仓库根: {spec}",
            ),
        )
    target = relative.as_posix()
    if path.startswith(WEB_UI_PREFIX):
        if (
            target == "components/" + "web_ui"
            or target.startswith(WEB_UI_PREFIX)
            or target == "contracts/generated/ts"
            or target.startswith(CONTRACT_TS_PREFIX)
        ):
            return ()
        return (
            ImportHit(
                path=path,
                line=line,
                rule="ts-web-ui-boundary",
                detail=f"web_ui 不得导入 {spec}",
            ),
        )
    if path.startswith(TESTING_WEB_UI_PREFIX) and (
        target.startswith(WEB_UI_SRC_PREFIX) or target == "components/" + "web_ui/src"
    ):
        return (
            ImportHit(
                path=path,
                line=line,
                rule="ts-testing-boundary",
                detail=f"testing/web_ui 不得导入 web_ui src: {spec}",
            ),
        )
    return ()


def _resolve_js_target(source: Path, spec: str) -> Path:
    raw = (source.parent / spec).resolve()
    if raw.exists():
        return raw
    for suffix in (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts", ".css"):
        candidate = Path(str(raw) + suffix)
        if candidate.exists():
            return candidate.resolve()
    for suffix in (".ts", ".tsx", ".js", ".jsx"):
        candidate = raw / f"index{suffix}"
        if candidate.exists():
            return candidate.resolve()
    return raw


class _JsImportScanner:
    def __init__(self, text: str, *, tsx: bool) -> None:
        self._text = text
        self._tsx = tsx
        self._index = 0
        self._length = len(text)
        self._regex_allowed = True
        self._specs: list[tuple[str, int]] = []
        self._pending_from = False
        self._awaiting_from = False
        self._brace_stack: list[str] = []
        self._pending_block_brace = False

    def scan(self) -> tuple[tuple[str, int], ...]:
        if self._text.startswith("#!"):
            self._skip_line()
        while self._index < self._length:
            char = self._text[self._index]
            if char in " \t\r\n\f\v":
                self._index += 1
                continue
            if char == "/" and self._peek(1) == "/":
                self._skip_line()
                continue
            if char == "/" and self._peek(1) == "*":
                self._skip_block_comment()
                continue
            if char in {"'", '"'}:
                if self._pending_from:
                    spec = self._read_string(char)
                    if spec is not None:
                        self._specs.append((spec, self._line_number(self._index)))
                    self._pending_from = False
                    self._awaiting_from = False
                else:
                    self._skip_string(char)
                self._regex_allowed = False
                continue
            if char == "`":
                self._skip_template()
                self._regex_allowed = False
                continue
            if char == "/" and self._regex_allowed:
                self._skip_regex()
                self._regex_allowed = False
                continue
            if char == "/" and not self._regex_allowed:
                self._index += 1
                if self._peek(0) == "=":
                    self._index += 1
                self._regex_allowed = True
                continue
            if char.isalpha() or char in {"_", "$"}:
                start = self._index
                word = self._take_ident()
                if word in _JS_IMPORT_WORDS:
                    self._handle_import_word(word, start)
                elif word == "from" and self._awaiting_from:
                    self._pending_from = True
                    self._regex_allowed = True
                else:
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
                self._index += 1
                self._regex_allowed = True
                continue
            self._take_punct(char)
        return tuple(self._specs)

    def _handle_import_word(self, word: str, start: int) -> None:
        self._regex_allowed = True
        self._pending_block_brace = False
        if word == "require":
            self._skip_ws()
            if self._peek(0) == "(":
                self._index += 1
                self._skip_ws()
                quote = self._peek(0)
                if quote in {"'", '"'}:
                    spec = self._read_string(quote)
                    if spec is not None:
                        self._specs.append((spec, self._line_number(start)))
                self._pending_from = False
                self._awaiting_from = False
            return
        if word == "import":
            self._skip_ws()
            if self._peek(0) == "(":
                self._index += 1
                self._skip_ws()
                quote = self._peek(0)
                if quote in {"'", '"'}:
                    spec = self._read_string(quote)
                    if spec is not None:
                        self._specs.append((spec, self._line_number(start)))
                self._pending_from = False
                self._awaiting_from = False
                return
            quote = self._peek(0)
            if quote in {"'", '"'}:
                spec = self._read_string(quote)
                if spec is not None:
                    self._specs.append((spec, self._line_number(start)))
                self._pending_from = False
                self._awaiting_from = False
                return
            self._awaiting_from = True
            self._pending_from = False
            return
        self._awaiting_from = True
        self._pending_from = False

    def _read_string(self, quote: str) -> str | None:
        self._index += 1
        chars: list[str] = []
        while self._index < self._length:
            char = self._text[self._index]
            if char == "\\":
                nxt = self._peek(1)
                chars.append(nxt)
                self._index += 2
                continue
            if char == quote:
                self._index += 1
                return "".join(chars)
            if char in "\n\r":
                return None
            chars.append(char)
            self._index += 1
        return None

    def _skip_string(self, quote: str) -> None:
        self._read_string(quote)

    def _skip_template(self) -> None:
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
                self._skip_template_expression()
                continue
            self._index += 1

    def _skip_template_expression(self) -> None:
        depth = 1
        previous = self._regex_allowed
        self._regex_allowed = True
        while self._index < self._length and depth > 0:
            char = self._text[self._index]
            if char in " \t\r\n\f\v":
                self._index += 1
                continue
            if char == "/" and self._peek(1) == "/":
                self._skip_line()
                continue
            if char == "/" and self._peek(1) == "*":
                self._skip_block_comment()
                continue
            if char in {"'", '"'}:
                self._skip_string(char)
                self._regex_allowed = False
                continue
            if char == "`":
                self._skip_template()
                self._regex_allowed = False
                continue
            if char == "{":
                depth += 1
                self._index += 1
                continue
            if char == "}":
                depth -= 1
                self._index += 1
                continue
            self._index += 1
        self._regex_allowed = previous

    def _skip_regex(self) -> None:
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

    def _skip_block_comment(self) -> None:
        self._index += 2
        while self._index < self._length - 1:
            if self._text[self._index] == "*" and self._text[self._index + 1] == "/":
                self._index += 2
                return
            self._index += 1
        self._index = self._length

    def _skip_line(self) -> None:
        while self._index < self._length and self._text[self._index] not in "\n\r":
            self._index += 1

    def _skip_ws(self) -> None:
        while self._index < self._length and self._text[self._index] in " \t\r\n\f\v":
            self._index += 1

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
        if char == ";":
            self._pending_from = False
            self._awaiting_from = False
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
