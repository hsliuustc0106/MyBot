"""Extract Python imports used by AG-02 and AG-03."""

from __future__ import annotations

import ast
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ImportRef:
    module: str
    names: tuple[str, ...]
    lineno: int


def parse_python_imports(path: Path) -> tuple[ImportRef, ...]:
    source = path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError:
        return ()

    refs: list[ImportRef] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                refs.append(ImportRef(module=alias.name, names=(), lineno=node.lineno))
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                continue
            if node.module is None:
                continue
            names = tuple(alias.name for alias in node.names if alias.name != "*")
            refs.append(ImportRef(module=node.module, names=names, lineno=node.lineno))
    return tuple(refs)


def top_level_module(module: str) -> str:
    return module.split(".", maxsplit=1)[0]


def is_stdlib(module: str) -> bool:
    return top_level_module(module) in sys.stdlib_module_names


def iter_python_files(files: tuple[Path, ...], directory: Path) -> tuple[Path, ...]:
    matched: list[Path] = []
    resolved_dir = directory.resolve()
    for path in files:
        if path.suffix != ".py":
            continue
        try:
            path.resolve().relative_to(resolved_dir)
        except ValueError:
            continue
        matched.append(path)
    return tuple(matched)
