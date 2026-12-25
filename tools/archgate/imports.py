"""Extract Python imports used by AG-02 and AG-03."""

from __future__ import annotations

import ast
import sys
from dataclasses import dataclass
from pathlib import Path

from tools.archgate.paths import is_under


@dataclass(frozen=True)
class ImportRef:
    module: str
    names: tuple[str, ...]
    lineno: int
    star: bool = False
    dynamic: bool = False
    unresolved_dynamic: bool = False


@dataclass(frozen=True)
class ParseResult:
    refs: tuple[ImportRef, ...]
    error: str | None = None


def parse_python_imports(path: Path, root: Path) -> ParseResult:
    try:
        source = path.read_text(encoding="utf-8")
    except OSError as exc:
        return ParseResult(refs=(), error=f"无法读取 Python 文件: {exc}")
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        lineno = exc.lineno if exc.lineno is not None else 0
        return ParseResult(refs=(), error=f"无法解析 Python 文件（第 {lineno} 行）: {exc.msg}")

    file_module, is_package = module_path_for(path, root)
    refs: list[ImportRef] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                refs.append(ImportRef(module=alias.name, names=(), lineno=node.lineno))
        elif isinstance(node, ast.ImportFrom):
            resolved = _resolve_import_from(node, file_module, is_package)
            if resolved is None:
                refs.append(
                    ImportRef(
                        module="",
                        names=(),
                        lineno=node.lineno,
                        unresolved_dynamic=True,
                    )
                )
                continue
            star = any(alias.name == "*" for alias in node.names)
            names = tuple(alias.name for alias in node.names if alias.name != "*")
            refs.append(
                ImportRef(
                    module=resolved,
                    names=names,
                    lineno=node.lineno,
                    star=star,
                )
            )
        elif isinstance(node, ast.Call):
            dynamic = _dynamic_import_ref(node)
            if dynamic is not None:
                refs.append(dynamic)
    return ParseResult(refs=tuple(refs))


def module_path_for(path: Path, root: Path) -> tuple[str, bool]:
    relative = path.resolve().relative_to(root.resolve())
    parts = list(relative.parts)
    is_package = parts[-1] == "__init__.py"
    if is_package:
        parts = parts[:-1]
    else:
        stem = parts[-1]
        parts[-1] = stem[:-3] if stem.endswith(".py") else stem
    if parts and parts[0] == "components":
        parts = parts[1:]
    return ".".join(parts), is_package


def _resolve_import_from(
    node: ast.ImportFrom,
    file_module: str,
    is_package: bool,
) -> str | None:
    if node.level == 0:
        return node.module
    package_parts = file_module.split(".") if file_module else []
    if not is_package and package_parts:
        package_parts = package_parts[:-1]
    up = node.level - 1
    if up > len(package_parts):
        return None
    if up:
        package_parts = package_parts[:-up]
    if node.module:
        package_parts.extend(node.module.split("."))
    if not package_parts:
        return None
    return ".".join(package_parts)


def _dynamic_import_ref(node: ast.Call) -> ImportRef | None:
    if not _is_dynamic_import_call(node):
        return None
    if not node.args:
        return ImportRef(
            module="",
            names=(),
            lineno=node.lineno,
            dynamic=True,
            unresolved_dynamic=True,
        )
    first = node.args[0]
    if isinstance(first, ast.Constant) and isinstance(first.value, str) and first.value:
        return ImportRef(
            module=first.value,
            names=(),
            lineno=node.lineno,
            dynamic=True,
        )
    return ImportRef(
        module="",
        names=(),
        lineno=node.lineno,
        dynamic=True,
        unresolved_dynamic=True,
    )


def _is_dynamic_import_call(node: ast.Call) -> bool:
    func = node.func
    if isinstance(func, ast.Name) and func.id in {"__import__", "import_module"}:
        return True
    return isinstance(func, ast.Attribute) and func.attr in {"__import__", "import_module"}


def top_level_module(module: str) -> str:
    return module.split(".", maxsplit=1)[0]


def is_stdlib(module: str) -> bool:
    return top_level_module(module) in sys.stdlib_module_names


def iter_python_files(files: tuple[Path, ...], directory: Path) -> tuple[Path, ...]:
    matched: list[Path] = []
    for path in files:
        if path.suffix != ".py":
            continue
        if is_under(path, directory):
            matched.append(path)
    return tuple(matched)


def iter_all_python_files(files: tuple[Path, ...]) -> tuple[Path, ...]:
    return tuple(path for path in files if path.suffix == ".py")
