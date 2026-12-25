"""Extract Python imports used by AG-02 and AG-03."""

from __future__ import annotations

import ast
import sys
from dataclasses import dataclass
from pathlib import Path

from tools.archgate.paths import is_under

_IMPORTLIB = "importlib"
_BUILTINS = "builtins"
_IMPORT_MODULE = "import_module"
_DUNDER_IMPORT = "__import__"
_DYNAMIC_FUNCS = frozenset({_IMPORT_MODULE, _DUNDER_IMPORT})


@dataclass(frozen=True)
class ImportRef:
    module: str
    names: tuple[str, ...]
    lineno: int
    star: bool = False
    dynamic: bool = False
    unresolved_dynamic: bool = False
    fromlist: tuple[str, ...] = ()
    bound_name: str | None = None


@dataclass(frozen=True)
class ParseResult:
    refs: tuple[ImportRef, ...]
    error: str | None = None


@dataclass
class _Bindings:
    importlib_names: set[str]
    builtins_names: set[str]
    dynamic_names: set[str]
    tainted_names: set[str]
    mapping_names: set[str]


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
    bindings = _collect_bindings(tree)
    refs: list[ImportRef] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                refs.append(
                    ImportRef(
                        module=normalize_module(alias.name),
                        names=(),
                        lineno=node.lineno,
                        bound_name=alias.asname or alias.name.split(".", maxsplit=1)[0],
                    )
                )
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
            module = normalize_module(resolved)
            if module == "components" and not star:
                for alias in node.names:
                    refs.append(
                        ImportRef(
                            module=alias.name,
                            names=(),
                            lineno=node.lineno,
                            bound_name=alias.asname or alias.name,
                        )
                    )
                continue
            refs.append(
                ImportRef(
                    module=module,
                    names=names,
                    lineno=node.lineno,
                    star=star or module == "components",
                )
            )
        elif isinstance(node, ast.Call):
            dynamic = _dynamic_import_ref(node, bindings)
            if dynamic is not None:
                refs.append(dynamic)
    refs.extend(_value_leak_refs(tree, bindings))
    refs.extend(_package_attribute_refs(tree, bindings, refs))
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


def _collect_bindings(tree: ast.AST) -> _Bindings:
    bindings = _Bindings(
        importlib_names={_IMPORTLIB},
        builtins_names={_BUILTINS},
        dynamic_names=set(_DYNAMIC_FUNCS),
        tainted_names=set(),
        mapping_names=set(),
    )
    assignments: list[tuple[str, ast.expr]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name
                if alias.name == _IMPORTLIB:
                    bindings.importlib_names.add(bound)
                if alias.name == _BUILTINS:
                    bindings.builtins_names.add(bound)
        elif isinstance(node, ast.ImportFrom) and node.module == _IMPORTLIB:
            for alias in node.names:
                if alias.name == "*":
                    bindings.dynamic_names.add(_IMPORT_MODULE)
                    continue
                if alias.name == _IMPORT_MODULE:
                    bindings.dynamic_names.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module == _BUILTINS:
            for alias in node.names:
                if alias.name == "*":
                    bindings.dynamic_names.add(_DUNDER_IMPORT)
                    continue
                if alias.name == _DUNDER_IMPORT:
                    bindings.dynamic_names.add(alias.asname or alias.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assignments.append((target.id, node.value))
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.value is not None
        ):
            assignments.append((node.target.id, node.value))

    changed = True
    while changed:
        changed = False
        for name, value in assignments:
            kind = _classify_value(value, bindings)
            if kind == "importlib" and name not in bindings.importlib_names:
                bindings.importlib_names.add(name)
                changed = True
            elif kind == "builtins" and name not in bindings.builtins_names:
                bindings.builtins_names.add(name)
                changed = True
            elif kind == "dynamic" and name not in bindings.dynamic_names:
                bindings.dynamic_names.add(name)
                changed = True
            elif _is_namespace_mapping(value, bindings) and name not in bindings.mapping_names:
                bindings.mapping_names.add(name)
                changed = True

    for name, value in assignments:
        kind = _classify_value(value, bindings)
        if name in bindings.dynamic_names and kind != "dynamic":
            bindings.tainted_names.add(name)
        if name in bindings.importlib_names and kind != "importlib" and name != _IMPORTLIB:
            bindings.tainted_names.add(name)
        if name in bindings.builtins_names and kind != "builtins" and name != _BUILTINS:
            bindings.tainted_names.add(name)
    return bindings


def _classify_value(value: ast.expr, bindings: _Bindings) -> str | None:
    if isinstance(value, ast.Name):
        if value.id in bindings.dynamic_names:
            return "dynamic"
        if value.id in bindings.importlib_names:
            return "importlib"
        if value.id in bindings.builtins_names:
            return "builtins"
        if value.id in _DYNAMIC_FUNCS:
            return "dynamic"
        return None
    if isinstance(value, ast.Attribute):
        if value.attr == _IMPORT_MODULE and _is_importlib_expr(value.value, bindings):
            return "dynamic"
        if value.attr == _DUNDER_IMPORT:
            return "dynamic"
        return None
    if _getattr_dynamic_kind(value, bindings) is not None:
        return "dynamic"
    return None


def _is_importlib_expr(node: ast.expr, bindings: _Bindings) -> bool:
    if isinstance(node, ast.Name) and node.id in bindings.importlib_names:
        return True
    return isinstance(node, ast.Attribute) and node.attr == _IMPORTLIB


def _is_builtins_expr(node: ast.expr, bindings: _Bindings) -> bool:
    if isinstance(node, ast.Name) and node.id in bindings.builtins_names:
        return True
    return isinstance(node, ast.Attribute) and node.attr == _BUILTINS


def _getattr_dynamic_kind(node: ast.expr, bindings: _Bindings) -> str | None:
    if not isinstance(node, ast.Call) or not _is_getattr_call(node):
        return None
    if len(node.args) < 2:
        if node.args and (
            _is_importlib_expr(node.args[0], bindings)
            or _is_builtins_expr(node.args[0], bindings)
        ):
            return "unresolved"
        return None
    target, attr = node.args[0], node.args[1]
    importlib_target = _is_importlib_expr(target, bindings)
    builtins_target = _is_builtins_expr(target, bindings)
    if not importlib_target and not builtins_target:
        if isinstance(target, ast.Name) and target.id in bindings.tainted_names:
            return "unresolved"
        return None
    if isinstance(attr, ast.Constant) and attr.value == _IMPORT_MODULE and importlib_target:
        return "dynamic"
    if isinstance(attr, ast.Constant) and attr.value == _DUNDER_IMPORT:
        return "dynamic"
    return "unresolved"


def _is_getattr_call(node: ast.Call) -> bool:
    func = node.func
    if isinstance(func, ast.Name) and func.id == "getattr":
        return True
    return isinstance(func, ast.Attribute) and func.attr == "getattr"


def _dynamic_import_ref(node: ast.Call, bindings: _Bindings) -> ImportRef | None:
    kind = _callee_kind(node.func, bindings)
    if kind is None:
        return None
    if kind == "unresolved":
        return ImportRef(
            module="",
            names=(),
            lineno=node.lineno,
            dynamic=True,
            unresolved_dynamic=True,
        )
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
        fromlist, unresolved = _fromlist_names(node)
        if unresolved:
            return ImportRef(
                module="",
                names=(),
                lineno=node.lineno,
                dynamic=True,
                unresolved_dynamic=True,
            )
        return ImportRef(
            module=normalize_module(first.value),
            names=(),
            lineno=node.lineno,
            dynamic=True,
            fromlist=fromlist,
        )
    return ImportRef(
        module="",
        names=(),
        lineno=node.lineno,
        dynamic=True,
        unresolved_dynamic=True,
    )


def _callee_kind(func: ast.expr, bindings: _Bindings) -> str | None:
    if isinstance(func, ast.Name):
        if func.id in bindings.tainted_names:
            return "unresolved"
        if func.id in bindings.dynamic_names or func.id in _DYNAMIC_FUNCS:
            return "dynamic"
        return None
    if isinstance(func, ast.Attribute):
        if func.attr == "__call__":
            return _callee_kind(func.value, bindings)
        if func.attr in _DYNAMIC_FUNCS:
            return "dynamic"
        if isinstance(func.value, ast.Name) and func.value.id in bindings.tainted_names:
            return "unresolved"
        return None
    getattr_kind = _getattr_dynamic_kind(func, bindings)
    if getattr_kind is not None:
        return getattr_kind
    return None


def _value_leak_refs(tree: ast.AST, bindings: _Bindings) -> list[ImportRef]:
    parents = _parent_map(tree)
    refs: list[ImportRef] = []
    seen: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.expr):
            continue
        if not _is_dynamic_func_value(node, bindings):
            continue
        parent = parents.get(node)
        if (
            isinstance(parent, ast.Call)
            and parent.func is node
            and _is_direct_dynamic_callee(node, bindings)
        ):
            continue
        if isinstance(parent, ast.Attribute) and parent.attr == "__call__":
            grandparent = parents.get(parent)
            if isinstance(grandparent, ast.Call) and grandparent.func is parent:
                continue
        marker = id(node)
        if marker in seen:
            continue
        seen.add(marker)
        refs.append(
            ImportRef(
                module="",
                names=(),
                lineno=getattr(node, "lineno", 0),
                dynamic=True,
                unresolved_dynamic=True,
            )
        )
    return refs


def _parent_map(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    parents: dict[ast.AST, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent
    return parents


def _is_direct_dynamic_callee(node: ast.expr, bindings: _Bindings) -> bool:
    if isinstance(node, (ast.Name, ast.Attribute)):
        return _callee_kind(node, bindings) is not None
    return isinstance(node, ast.Call) and _getattr_dynamic_kind(node, bindings) is not None


def _is_dynamic_func_value(node: ast.expr, bindings: _Bindings) -> bool:
    if isinstance(node, ast.Name):
        if node.id in bindings.tainted_names:
            return True
        return node.id in bindings.dynamic_names or node.id in _DYNAMIC_FUNCS
    if isinstance(node, ast.Attribute):
        if node.attr == "__call__" and _is_dynamic_func_value(node.value, bindings):
            return True
        if node.attr in _DYNAMIC_FUNCS:
            return True
        return isinstance(node.value, ast.Name) and node.value.id in bindings.tainted_names
    if isinstance(node, ast.Call) and _getattr_dynamic_kind(node, bindings) is not None:
        return True
    return _lookup_dynamic_kind(node, bindings) is not None


def _lookup_dynamic_kind(node: ast.expr, bindings: _Bindings) -> str | None:
    if not isinstance(node, ast.Subscript):
        return None
    if not _is_namespace_mapping(node.value, bindings):
        return None
    key = node.slice
    if isinstance(key, ast.Constant) and isinstance(key.value, str):
        if key.value in _DYNAMIC_FUNCS:
            return "dynamic"
        return None
    return "unresolved"


def _is_namespace_mapping(node: ast.expr, bindings: _Bindings) -> bool:
    if isinstance(node, ast.Name) and node.id in bindings.mapping_names:
        return True
    if isinstance(node, ast.Attribute) and node.attr == "__dict__":
        return _is_importlib_expr(node.value, bindings) or _is_builtins_expr(
            node.value, bindings
        )
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    name = func.id if isinstance(func, ast.Name) else None
    if name in {"globals", "locals"}:
        return True
    if name != "vars" or not node.args:
        return False
    return _is_importlib_expr(node.args[0], bindings) or _is_builtins_expr(
        node.args[0], bindings
    )


def normalize_module(module: str) -> str:
    prefix = "components."
    if module.startswith(prefix):
        return module[len(prefix) :]
    return module


def top_level_module(module: str) -> str:
    return normalize_module(module).split(".", maxsplit=1)[0]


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


def _fromlist_names(node: ast.Call) -> tuple[tuple[str, ...], bool]:
    value: ast.expr | None = None
    if len(node.args) >= 4:
        value = node.args[3]
    for keyword in node.keywords:
        if keyword.arg == "fromlist":
            value = keyword.value
    if value is None:
        return (), False
    if not isinstance(value, (ast.List, ast.Tuple)):
        return (), True
    names: list[str] = []
    for element in value.elts:
        if isinstance(element, ast.Constant) and isinstance(element.value, str):
            names.append(element.value)
        else:
            return (), True
    return tuple(names), False


def _package_attribute_refs(
    tree: ast.AST,
    bindings: _Bindings,
    refs: list[ImportRef],
) -> list[ImportRef]:
    packages = _package_bindings(tree, bindings, refs)
    extra: list[ImportRef] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr != "__call__":
            module = _resolve_expr_module(node, packages, bindings)
            if module is None or module == "components":
                continue
            extra.append(
                ImportRef(
                    module=module,
                    names=(),
                    lineno=node.lineno,
                )
            )
        elif isinstance(node, ast.Call) and _is_getattr_call(node) and len(node.args) >= 2:
            module = _resolve_expr_module(node.args[0], packages, bindings)
            if module is None:
                continue
            attr = node.args[1]
            if isinstance(attr, ast.Constant) and isinstance(attr.value, str):
                resolved = _join_module(module, attr.value)
                if resolved == "components":
                    continue
                extra.append(
                    ImportRef(
                        module=resolved,
                        names=(),
                        lineno=node.lineno,
                    )
                )
            else:
                extra.append(
                    ImportRef(
                        module="",
                        names=(),
                        lineno=node.lineno,
                        unresolved_dynamic=True,
                    )
                )
    return extra


def _package_bindings(
    tree: ast.AST,
    bindings: _Bindings,
    refs: list[ImportRef],
) -> dict[str, str]:
    packages: dict[str, str] = {}
    for ref in refs:
        if ref.bound_name and ref.module and "." not in ref.module:
            packages[ref.bound_name] = ref.module
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                module = _dynamic_package_module(node.value, bindings)
                if module is not None:
                    packages[target.id] = module
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.value is not None
        ):
            module = _dynamic_package_module(node.value, bindings)
            if module is not None:
                packages[node.target.id] = module
    return packages


def _dynamic_package_module(node: ast.expr, bindings: _Bindings) -> str | None:
    if not isinstance(node, ast.Call):
        return None
    if _callee_kind(node.func, bindings) != "dynamic" or not node.args:
        return None
    first = node.args[0]
    if isinstance(first, ast.Constant) and isinstance(first.value, str) and first.value:
        module = normalize_module(first.value)
        if module == "components" or "." not in module:
            return module
    return None


def _resolve_expr_module(
    node: ast.expr,
    packages: dict[str, str],
    bindings: _Bindings,
) -> str | None:
    if isinstance(node, ast.Name):
        return packages.get(node.id)
    if isinstance(node, ast.Attribute):
        parent = _resolve_expr_module(node.value, packages, bindings)
        if parent is None:
            return None
        return _join_module(parent, node.attr)
    return _dynamic_package_module(node, bindings)


def _join_module(parent: str, attr: str) -> str:
    if parent == "components":
        return attr
    return f"{parent}.{attr}"


def iter_all_python_files(files: tuple[Path, ...]) -> tuple[Path, ...]:
    return tuple(path for path in files if path.suffix == ".py")
