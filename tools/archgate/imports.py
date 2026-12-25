"""Extract Python imports used by AG-02 and AG-03."""

from __future__ import annotations

import ast
import sys
from dataclasses import dataclass
from pathlib import Path

from tools.archgate.paths import is_under

_IMPORTLIB = "importlib"
_IMPORTLIB_UTIL = "importlib.util"
_IMPORTLIB_MACHINERY = "importlib.machinery"
_BUILTINS = "builtins"
_IMPORT_MODULE = "import_module"
_DUNDER_IMPORT = "__import__"
_DYNAMIC_FUNCS = frozenset({_IMPORT_MODULE, _DUNDER_IMPORT})
_REFLECTION_IMPORT_ROOTS = (
    "importlib",
    "sys",
    "builtins",
    "pkgutil",
    "runpy",
    "zipimport",
    "unittest",
    "unittest.mock",
    "mock",
    "pydoc",
    "pickle",
    "_pickle",
    "logging.config",
)
_UTIL_LOADERS = frozenset(
    {
        "find_spec",
        "spec_from_file_location",
        "spec_from_loader",
        "module_from_spec",
        "LazyLoader",
    }
)
_MACHINERY_LOADERS = frozenset(
    {
        "PathFinder",
        "SourceFileLoader",
        "SourcelessFileLoader",
        "ExtensionFileLoader",
        "BuiltinImporter",
        "FrozenImporter",
        "ModuleSpec",
        "FileFinder",
    }
)
_FIND_SPEC = "find_spec"
_BUILTINS_DICT_ATTRS = frozenset(
    {
        "items",
        "keys",
        "values",
        "copy",
        "update",
        "clear",
        "pop",
        "popitem",
        "setdefault",
    }
)
_LOADER_FUNCS = _UTIL_LOADERS | _MACHINERY_LOADERS | frozenset({"find_spec"})


@dataclass(frozen=True)
class ImportRef:
    module: str
    names: tuple[str, ...]
    lineno: int
    star: bool = False
    dynamic: bool = False
    unresolved_dynamic: bool = False
    module_escape: bool = False
    fromlist: tuple[str, ...] = ()
    bound_name: str | None = None


@dataclass(frozen=True)
class ParseResult:
    refs: tuple[ImportRef, ...]
    error: str | None = None


@dataclass
class _Bindings:
    importlib_names: set[str]
    util_names: set[str]
    machinery_names: set[str]
    loader_names: set[str]
    builtins_names: set[str]
    dynamic_names: set[str]
    dunder_import_names: set[str]
    tainted_names: set[str]
    mapping_names: set[str]
    builtins_mapping_names: set[str]
    getattr_names: set[str]
    name_loaders: _NameLoaders | None = None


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
                        bound_name=_import_bound_name(alias),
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
    packages = _package_bindings(tree, bindings, refs, root)
    refs.extend(_loader_refs(tree, bindings, packages))
    refs.extend(_foreign_reflection_refs(tree, bindings, packages))
    refs.extend(_package_attribute_refs(tree, bindings, refs, root, packages))
    refs.extend(_sensitive_leak_refs(tree, bindings, refs, root, packages))
    loaders = _collect_name_loaders(tree)
    refs.extend(_operator_access_refs(tree, bindings, packages, loaders))
    refs.extend(_partial_wrapper_refs(tree, bindings, packages, loaders))
    refs.extend(_dynamic_code_refs(tree, bindings, packages))
    refs.extend(_builtins_access_refs(tree, bindings))
    refs.extend(_module_mapping_value_refs(tree, bindings, refs, root, packages))
    refs.extend(_name_loader_refs(tree, root, loaders, path))
    refs.extend(_name_loader_handle_refs(tree, bindings, packages, loaders))
    refs.extend(_non_name_handle_assign_refs(tree, bindings, packages, loaders))
    refs.extend(_dunder_globals_refs(tree, bindings))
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
        util_names=set(),
        machinery_names=set(),
        loader_names=set(),
        builtins_names=set(),
        dynamic_names=set(_DYNAMIC_FUNCS),
        dunder_import_names={_DUNDER_IMPORT},
        tainted_names=set(),
        mapping_names=set(),
        builtins_mapping_names={"__builtins__"},
        getattr_names={"getattr"},
    )
    assignments: list[tuple[str, ast.expr]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == _IMPORTLIB:
                    bindings.importlib_names.add(alias.asname or alias.name)
                elif alias.name == _IMPORTLIB_UTIL:
                    if alias.asname:
                        bindings.util_names.add(alias.asname)
                    else:
                        bindings.importlib_names.add(_IMPORTLIB)
                elif alias.name == _IMPORTLIB_MACHINERY:
                    if alias.asname:
                        bindings.machinery_names.add(alias.asname)
                    else:
                        bindings.importlib_names.add(_IMPORTLIB)
                if alias.name == _BUILTINS:
                    bindings.builtins_names.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module == _IMPORTLIB:
            for alias in node.names:
                if alias.name == "*":
                    bindings.dynamic_names.add(_IMPORT_MODULE)
                    bindings.util_names.add("util")
                    bindings.machinery_names.add("machinery")
                    continue
                bound_name = alias.asname or alias.name
                if alias.name == _IMPORT_MODULE:
                    bindings.dynamic_names.add(bound_name)
                elif alias.name == "util":
                    bindings.util_names.add(bound_name)
                elif alias.name == "machinery":
                    bindings.machinery_names.add(bound_name)
        elif isinstance(node, ast.ImportFrom) and node.module == _IMPORTLIB_UTIL:
            for alias in node.names:
                if alias.name == "*":
                    bindings.loader_names.update(_UTIL_LOADERS)
                    continue
                if alias.name in _UTIL_LOADERS:
                    bindings.loader_names.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module == _IMPORTLIB_MACHINERY:
            for alias in node.names:
                if alias.name == "*":
                    bindings.loader_names.update(_MACHINERY_LOADERS)
                    continue
                if alias.name in _MACHINERY_LOADERS:
                    bindings.loader_names.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module == _BUILTINS:
            for alias in node.names:
                if alias.name == "*":
                    bindings.dynamic_names.add(_DUNDER_IMPORT)
                    bindings.dunder_import_names.add(_DUNDER_IMPORT)
                    continue
                if alias.name == _DUNDER_IMPORT:
                    bound_import = alias.asname or alias.name
                    bindings.dynamic_names.add(bound_import)
                    bindings.dunder_import_names.add(bound_import)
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
            elif kind == "util" and name not in bindings.util_names:
                bindings.util_names.add(name)
                changed = True
            elif kind == "machinery" and name not in bindings.machinery_names:
                bindings.machinery_names.add(name)
                changed = True
            elif kind == "loader" and name not in bindings.loader_names:
                bindings.loader_names.add(name)
                changed = True
            elif _is_namespace_mapping(value, bindings) and name not in bindings.mapping_names:
                bindings.mapping_names.add(name)
                changed = True
            if (
                _is_builtins_mapping_source(value, bindings)
                and name not in bindings.builtins_mapping_names
            ):
                bindings.builtins_mapping_names.add(name)
                changed = True
            elif _is_getattr_value(value, bindings) and name not in bindings.getattr_names:
                bindings.getattr_names.add(name)
                changed = True
            if (
                _is_dunder_import_value(value, bindings)
                and name not in bindings.dunder_import_names
            ):
                bindings.dunder_import_names.add(name)
                changed = True

    for name, value in assignments:
        kind = _classify_value(value, bindings)
        if name in bindings.dynamic_names and kind != "dynamic":
            bindings.tainted_names.add(name)
        if name in bindings.importlib_names and kind != "importlib" and name != _IMPORTLIB:
            bindings.tainted_names.add(name)
        if name in bindings.builtins_names and kind != "builtins" and name != _BUILTINS:
            bindings.tainted_names.add(name)
        if (
            name in bindings.getattr_names
            and not _is_getattr_value(value, bindings)
            and name != "getattr"
        ):
            bindings.tainted_names.add(name)
    bindings.name_loaders = _collect_name_loaders(tree)
    return bindings


def _classify_value(value: ast.expr, bindings: _Bindings) -> str | None:
    if isinstance(value, ast.Name):
        if value.id in bindings.dynamic_names:
            return "dynamic"
        if value.id in bindings.importlib_names:
            return "importlib"
        if value.id in bindings.util_names:
            return "util"
        if value.id in bindings.machinery_names:
            return "machinery"
        if value.id in bindings.loader_names:
            return "loader"
        if value.id in bindings.builtins_names:
            return "builtins"
        if value.id in _DYNAMIC_FUNCS:
            return "dynamic"
        return None
    if isinstance(value, ast.Attribute):
        if value.attr == _IMPORT_MODULE and _is_importlib_expr(value.value, bindings):
            return "dynamic"
        if value.attr == "util" and _is_importlib_expr(value.value, bindings):
            return "util"
        if value.attr == "machinery" and _is_importlib_expr(value.value, bindings):
            return "machinery"
        if _is_loader_attr(value, bindings):
            return "loader"
        if value.attr == _DUNDER_IMPORT:
            return "dynamic"
        return None
    if _getattr_dynamic_kind(value, bindings) is not None:
        return "dynamic"
    if _lookup_dynamic_kind(value, bindings) == "dynamic":
        return "dynamic"
    return None


def _is_importlib_expr(node: ast.expr, bindings: _Bindings) -> bool:
    if isinstance(node, ast.Name) and node.id in bindings.importlib_names:
        return True
    return isinstance(node, ast.Attribute) and node.attr == _IMPORTLIB


def _is_util_expr(node: ast.expr, bindings: _Bindings) -> bool:
    if isinstance(node, ast.Name) and node.id in bindings.util_names:
        return True
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "util"
        and _is_importlib_expr(node.value, bindings)
    )


def _is_machinery_expr(node: ast.expr, bindings: _Bindings) -> bool:
    if isinstance(node, ast.Name) and node.id in bindings.machinery_names:
        return True
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "machinery"
        and _is_importlib_expr(node.value, bindings)
    )


def _is_loader_attr(node: ast.expr, bindings: _Bindings) -> bool:
    if not isinstance(node, ast.Attribute):
        return False
    if node.attr in _UTIL_LOADERS and _is_util_expr(node.value, bindings):
        return True
    if node.attr in _MACHINERY_LOADERS and _is_machinery_expr(node.value, bindings):
        return True
    if node.attr == "find_spec" and isinstance(node.value, ast.Name):
        return node.value.id in bindings.loader_names
    return (
        node.attr == "find_spec"
        and isinstance(node.value, ast.Attribute)
        and node.value.attr == "PathFinder"
        and _is_machinery_expr(node.value.value, bindings)
    )


def _is_builtins_expr(node: ast.expr, bindings: _Bindings) -> bool:
    if isinstance(node, ast.Name) and (
        node.id in bindings.builtins_names or node.id == "__builtins__"
    ):
        return True
    return isinstance(node, ast.Attribute) and node.attr in {_BUILTINS, "__builtins__"}


def _getattr_dynamic_kind(node: ast.expr, bindings: _Bindings) -> str | None:
    if not isinstance(node, ast.Call) or not _is_getattr_call(node, bindings):
        return None
    if len(node.args) < 2:
        if node.args and (
            _is_importlib_expr(node.args[0], bindings) or _is_builtins_expr(node.args[0], bindings)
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


def _is_getattr_value(node: ast.expr, bindings: _Bindings) -> bool:
    if isinstance(node, ast.Name) and node.id in bindings.getattr_names:
        return True
    return isinstance(node, ast.Attribute) and node.attr == "getattr"


def _is_getattr_call(node: ast.Call, bindings: _Bindings) -> bool:
    func = node.func
    if isinstance(func, ast.Name) and (
        func.id in bindings.getattr_names or func.id in bindings.tainted_names
    ):
        return func.id in bindings.getattr_names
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
        resolved = _resolve_dynamic_module(node, first.value)
        if resolved is None:
            return ImportRef(
                module="",
                names=(),
                lineno=node.lineno,
                dynamic=True,
                unresolved_dynamic=True,
            )
        if _is_reflection_import_name(resolved):
            return ImportRef(
                module="",
                names=(),
                lineno=node.lineno,
                dynamic=True,
                unresolved_dynamic=True,
            )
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
            module=resolved,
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
    lookup_kind = _lookup_dynamic_kind(func, bindings)
    if lookup_kind is not None:
        return lookup_kind
    return None


def _is_reflection_import_name(name: str) -> bool:
    module = normalize_module(name)
    return any(module == root or module.startswith(f"{root}.") for root in _REFLECTION_IMPORT_ROOTS)


def _is_dunder_import_value(node: ast.expr, bindings: _Bindings) -> bool:
    if isinstance(node, ast.Name):
        return node.id in bindings.dunder_import_names
    if isinstance(node, ast.Attribute):
        if node.attr == "__call__":
            return _is_dunder_import_value(node.value, bindings)
        return node.attr == _DUNDER_IMPORT
    if isinstance(node, ast.Call) and _is_getattr_call(node, bindings) and len(node.args) >= 2:
        attr = node.args[1]
        return isinstance(attr, ast.Constant) and attr.value == _DUNDER_IMPORT
    return _lookup_dunder_import(node, bindings)


def _lookup_dunder_import(node: ast.expr, bindings: _Bindings) -> bool:
    key: ast.expr | None = None
    if isinstance(node, ast.Subscript):
        key = node.slice
    elif (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and node.args
    ):
        key = node.args[0]
    if not isinstance(key, ast.Constant) or key.value != _DUNDER_IMPORT:
        return False
    return _lookup_dynamic_kind(node, bindings) == "dynamic"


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
    if isinstance(node, ast.Call) and _getattr_dynamic_kind(node, bindings) is not None:
        return True
    return _lookup_dynamic_kind(node, bindings) is not None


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
    extracted = _mapping_lookup(node, bindings)
    if extracted is None:
        return None
    mapping, key = extracted
    if not _is_namespace_mapping(mapping, bindings):
        return None
    if _is_loader_namespace_mapping(mapping, bindings):
        return "unresolved"
    if isinstance(key, ast.Constant) and isinstance(key.value, str):
        if key.value in _DYNAMIC_FUNCS:
            return "dynamic"
        return None
    return "unresolved"


def _mapping_lookup(
    node: ast.expr,
    bindings: _Bindings,
) -> tuple[ast.expr, ast.expr] | None:
    if isinstance(node, ast.Subscript):
        return node.value, node.slice
    if isinstance(node, ast.Call):
        return _mapping_get_key(node, bindings)
    return None


def _mapping_get_key(
    node: ast.Call,
    bindings: _Bindings,
) -> tuple[ast.expr, ast.expr] | None:
    func = node.func
    if not isinstance(func, ast.Attribute) or func.attr != "get" or not node.args:
        return None
    if not _is_namespace_mapping(func.value, bindings):
        return None
    return func.value, node.args[0]


def _is_namespace_mapping(node: ast.expr, bindings: _Bindings) -> bool:
    if isinstance(node, ast.Name) and (
        node.id in bindings.mapping_names or node.id == "__builtins__"
    ):
        return True
    if isinstance(node, ast.Attribute) and node.attr == "__dict__":
        return (
            _is_importlib_expr(node.value, bindings)
            or _is_builtins_expr(node.value, bindings)
            or _is_loader_module_mapping_source(node.value, bindings)
        )
    if isinstance(node, ast.Attribute) and node.attr == "__builtins__":
        return True
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    name = func.id if isinstance(func, ast.Name) else None
    if name in {"globals", "locals"}:
        return True
    if name == "vars" and not node.args:
        return True
    if name != "vars" or not node.args:
        return False
    if _is_importlib_expr(node.args[0], bindings) or _is_builtins_expr(node.args[0], bindings):
        return True
    return _is_loader_module_mapping_source(node.args[0], bindings)


def _is_loader_module_mapping_source(node: ast.expr, bindings: _Bindings) -> bool:
    loaders = bindings.name_loaders
    if loaders is None:
        return False
    if isinstance(node, ast.Name):
        return node.id in (
            loaders.pkgutil_names
            | loaders.runpy_names
            | loaders.zipimport_names
            | loaders.mock_module_names
            | loaders.unittest_names
            | loaders.pydoc_names
            | loaders.resources_names
            | loaders.pickle_names
            | loaders.logging_config_names
        )
    return (
        _is_resources_module_expr(node, loaders)
        or _is_logging_config_expr(node, loaders)
        or _is_mock_module_expr(node, loaders)
    )


def _is_loader_namespace_mapping(node: ast.expr, bindings: _Bindings) -> bool:
    if isinstance(node, ast.Attribute) and node.attr == "__dict__":
        return _is_loader_module_mapping_source(node.value, bindings)
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "vars"
        and bool(node.args)
        and _is_loader_module_mapping_source(node.args[0], bindings)
    )


def _loader_refs(
    tree: ast.AST,
    bindings: _Bindings,
    packages: _PkgTable,
) -> list[ImportRef]:
    refs: list[ImportRef] = []
    parents = _parent_map(tree)
    seen: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _is_loader_callee(node.func, bindings):
            refs.append(_loader_call_ref(node, packages, bindings))
            continue
        if not isinstance(node, ast.expr) or not _is_loader_value(node, bindings):
            continue
        parent = parents.get(node)
        if isinstance(parent, ast.Call) and parent.func is node:
            continue
        if isinstance(parent, ast.Attribute) and parent.value is node:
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


def _is_loader_callee(node: ast.expr, bindings: _Bindings) -> bool:
    if isinstance(node, ast.Name) and node.id in bindings.loader_names:
        return True
    return _is_loader_attr(node, bindings)


def _is_loader_value(node: ast.expr, bindings: _Bindings) -> bool:
    if isinstance(node, ast.Name) and (
        node.id in bindings.loader_names
        or node.id in bindings.util_names
        or node.id in bindings.machinery_names
    ):
        return True
    return (
        _is_loader_attr(node, bindings)
        or _is_util_expr(node, bindings)
        or _is_machinery_expr(node, bindings)
    )


def _loader_call_ref(
    node: ast.Call,
    packages: _PkgTable,
    bindings: _Bindings,
) -> ImportRef:
    if not _is_conditional_find_spec_call(node, bindings):
        return ImportRef(
            module="",
            names=(),
            lineno=node.lineno,
            dynamic=True,
            unresolved_dynamic=True,
        )
    target = _loader_target_name(node)
    if target is None:
        return ImportRef(
            module="",
            names=(),
            lineno=node.lineno,
            dynamic=True,
            unresolved_dynamic=True,
        )
    top = top_level_module(target)
    if top in packages.component_names or top == "components":
        return ImportRef(
            module="",
            names=(),
            lineno=node.lineno,
            dynamic=True,
            unresolved_dynamic=True,
        )
    return ImportRef(
        module=normalize_module(target),
        names=(),
        lineno=node.lineno,
        dynamic=True,
    )


def _is_conditional_find_spec_call(node: ast.Call, bindings: _Bindings) -> bool:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id == _FIND_SPEC
    if not isinstance(func, ast.Attribute) or func.attr != _FIND_SPEC:
        return False
    return _is_util_expr(func.value, bindings) or _is_importlib_expr(func.value, bindings)


def _loader_target_name(node: ast.Call) -> str | None:
    func = node.func
    kind = None
    if isinstance(func, ast.Name):
        kind = func.id
    elif isinstance(func, ast.Attribute):
        kind = func.attr
    if kind in {"LazyLoader", "module_from_spec", "PathFinder", "ModuleSpec", "FileFinder"}:
        return None
    value: ast.expr | None = None
    if node.args:
        value = node.args[0]
    for keyword in node.keywords:
        if keyword.arg in {"name", "fullname"}:
            value = keyword.value
    if isinstance(value, ast.Constant) and isinstance(value.value, str) and value.value:
        return value.value
    return None


_FOREIGN_HANDLE_ATTRS = frozenset(
    {"sys", "importlib", "builtins", "__builtins__", "__import__", "import_module"}
)


def _foreign_reflection_refs(
    tree: ast.AST,
    bindings: _Bindings,
    packages: _PkgTable,
) -> list[ImportRef]:
    refs: list[ImportRef] = []
    for node in ast.walk(tree):
        hit = False
        lineno = getattr(node, "lineno", 0)
        if isinstance(node, ast.Attribute) and node.attr in _FOREIGN_HANDLE_ATTRS:
            hit = not _is_direct_handle_attr(node, bindings, packages)
        elif (
            isinstance(node, ast.Subscript) and _is_unproven_modules_mapping(node.value, packages)
        ) or (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "get"
            and _is_unproven_modules_mapping(node.func.value, packages)
        ):
            hit = True
        if hit:
            refs.append(
                ImportRef(
                    module="",
                    names=(),
                    lineno=lineno,
                    dynamic=True,
                    unresolved_dynamic=True,
                )
            )
    return refs


def _is_direct_handle_attr(
    node: ast.Attribute,
    bindings: _Bindings,
    packages: _PkgTable,
) -> bool:
    if node.attr == "import_module" and _is_importlib_expr(node.value, bindings):
        return not _expr_locally_shadowed(node.value, packages)
    if node.attr == "__import__" and _is_builtins_expr(node.value, bindings):
        return not _expr_locally_shadowed(node.value, packages)
    return False


def _expr_locally_shadowed(node: ast.expr, packages: _PkgTable) -> bool:
    return isinstance(node, ast.Name) and packages.is_param_name(node, node.id)


def _is_proven_sys_name(node: ast.expr, packages: _PkgTable) -> bool:
    return (
        isinstance(node, ast.Name)
        and node.id in packages.sys_names
        and not packages.is_param_name(node, node.id)
    )


def _is_unproven_modules_mapping(node: ast.expr, packages: _PkgTable) -> bool:
    if isinstance(node, ast.Name) and node.id in packages.modules_names:
        return False
    if not isinstance(node, ast.Attribute) or node.attr != "modules":
        return False
    return not _is_proven_sys_name(node.value, packages)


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
    root: Path,
    packages: _PkgTable | None = None,
) -> list[ImportRef]:
    if packages is None:
        packages = _package_bindings(tree, bindings, refs, root)
    extra: list[ImportRef] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr != "__call__":
            if _unresolved_mapping_access(node.value, packages):
                extra.append(
                    ImportRef(
                        module="",
                        names=(),
                        lineno=node.lineno,
                        unresolved_dynamic=True,
                    )
                )
                continue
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
        elif (
            isinstance(node, ast.Call) and _is_getattr_call(node, bindings) and len(node.args) >= 2
        ):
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
        elif isinstance(node, ast.Subscript):
            extracted = _component_mapping_access(node.value, node.slice, packages, bindings)
            if extracted is not None:
                extra.append(extracted)
        elif isinstance(node, ast.Call):
            extracted = _component_mapping_get(node, packages, bindings)
            if extracted is not None:
                extra.append(extracted)
    return extra


_SCOPE_NODES = (
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.Lambda,
    ast.ClassDef,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
)


class _PkgTable:
    def __init__(self) -> None:
        self.module: dict[str, str] = {}
        self.scoped: dict[int, dict[str, str]] = {}
        self.locals: dict[int, set[str]] = {}
        self.params: dict[int, set[str]] = {}
        self.globals: dict[int, set[str]] = {}
        self.nonlocals: dict[int, set[str]] = {}
        self.parent: dict[int, int | None] = {}
        self.scope_nodes: dict[int, ast.AST] = {}
        self.node_scope: dict[int, int] = {}
        self.imported_modules: set[str] = set()
        self.sys_names: set[str] = {"sys"}
        self.modules_names: set[str] = set()
        self.scope_mapping_names: set[str] = set()
        self.component_names: set[str] = set()
        self.callables: dict[str, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda] = {}

    def lookup(self, node: ast.AST, name: str) -> str | None:
        scope_id = self.node_scope.get(id(node))
        seen: set[int] = set()
        while scope_id is not None and scope_id not in seen:
            seen.add(scope_id)
            declared_global = self.globals.get(scope_id)
            if declared_global is not None and name in declared_global:
                return self.module.get(name)
            local = self.scoped.get(scope_id, {})
            if name in local:
                return local[name]
            declared_nonlocal = self.nonlocals.get(scope_id)
            if declared_nonlocal is not None and name in declared_nonlocal:
                scope_id = self._enclosing_function_scope(scope_id)
                continue
            local_names = self.locals.get(scope_id)
            if local_names is not None and name in local_names:
                return None
            parent = self.parent.get(scope_id)
            scope_node = self.scope_nodes.get(scope_id)
            if (
                isinstance(scope_node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
                and parent is not None
                and isinstance(self.scope_nodes.get(parent), ast.ClassDef)
            ):
                parent = self.parent.get(parent)
            scope_id = parent
        return self.module.get(name)

    def _enclosing_function_scope(self, scope_id: int) -> int | None:
        parent = self.parent.get(scope_id)
        while parent is not None:
            node = self.scope_nodes.get(parent)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                return parent
            parent = self.parent.get(parent)
        return None

    def bind(self, node: ast.AST, name: str, module: str) -> bool:
        scope_id = self._binding_scope(node, name)
        bucket = self.module if scope_id is None else self.scoped.setdefault(scope_id, {})
        if bucket.get(name) != module:
            bucket[name] = module
            return True
        return False

    def _binding_scope(self, node: ast.AST, name: str) -> int | None:
        scope_id = self.node_scope.get(id(node))
        if scope_id is None:
            return None
        declared_global = self.globals.get(scope_id)
        if declared_global is not None and name in declared_global:
            return None
        declared_nonlocal = self.nonlocals.get(scope_id)
        if declared_nonlocal is not None and name in declared_nonlocal:
            return self._enclosing_function_scope(scope_id)
        return scope_id

    def is_local_name(self, node: ast.AST, name: str) -> bool:
        scope_id = self.node_scope.get(id(node))
        if scope_id is None:
            return False
        local_names = self.locals.get(scope_id)
        return local_names is not None and name in local_names

    def is_param_name(self, node: ast.AST, name: str) -> bool:
        scope_id = self.node_scope.get(id(node))
        if scope_id is None:
            return False
        param_names = self.params.get(scope_id)
        return param_names is not None and name in param_names


def _package_bindings(
    tree: ast.AST,
    bindings: _Bindings,
    refs: list[ImportRef],
    root: Path,
) -> _PkgTable:
    table = _PkgTable()
    _index_scopes(tree, table)
    for ref in refs:
        if not ref.bound_name or not ref.module:
            continue
        if ref.bound_name == "components" or ref.module == "components":
            table.module[ref.bound_name] = "components"
        elif "." not in ref.module:
            table.module[ref.bound_name] = ref.module
        elif ref.bound_name == ref.module.split(".", maxsplit=1)[0]:
            table.module[ref.bound_name] = ref.bound_name
    if _has_components_star(tree):
        table.module.update(_component_dir_bindings(root))
    modules_names, sys_names, imported_modules = _sys_modules_names(tree)
    table.imported_modules = imported_modules
    table.sys_names = sys_names
    table.modules_names = modules_names
    table.scope_mapping_names = _scope_mapping_names(tree)
    table.component_names = set(_component_dir_bindings(root))
    table.callables = _callable_index(tree)
    _CONTAINERS.clear()
    changed = True
    while changed:
        changed = False
        for node, name, module in _copied_package_bindings(tree, table, bindings):
            if name.count(".") == 1 and name.split(".", maxsplit=1)[0][:1].isupper():
                if table.module.get(name) != module:
                    table.module[name] = module
                    changed = True
                continue
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                scope = table.scoped.setdefault(id(node), {})
                if scope.get(name) != module:
                    scope[name] = module
                    changed = True
                continue
            if table.bind(node, name, module):
                changed = True
        if _bind_call_arguments(tree, table, bindings):
            changed = True
        if _refresh_containers(tree, table, bindings):
            changed = True
    return table


def _index_scopes(tree: ast.AST, table: _PkgTable) -> None:
    def visit(node: ast.AST, scope_id: int | None) -> None:
        if scope_id is not None:
            table.node_scope[id(node)] = scope_id
        next_scope = scope_id
        if isinstance(node, _SCOPE_NODES):
            next_scope = id(node)
            table.parent[next_scope] = scope_id
            table.scope_nodes[next_scope] = node
            declared_global = _scope_decl(node, ast.Global)
            declared_nonlocal = _scope_decl(node, ast.Nonlocal)
            table.globals[next_scope] = declared_global
            table.nonlocals[next_scope] = declared_nonlocal
            table.locals[next_scope] = _scope_locals(node) - declared_global - declared_nonlocal
            table.params[next_scope] = _scope_params(node) - declared_global - declared_nonlocal
        for child in ast.iter_child_nodes(node):
            visit(child, next_scope if isinstance(node, _SCOPE_NODES) else scope_id)

    visit(tree, None)


def _scope_decl(node: ast.AST, kind: type[ast.Global] | type[ast.Nonlocal]) -> set[str]:
    names: set[str] = set()
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return names
    for child in _scope_nodes(node):
        if isinstance(child, kind):
            names.update(child.names)
    return names


def _scope_params(node: ast.AST) -> set[str]:
    names: set[str] = set()
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        return names
    args = node.args
    for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs):
        names.add(arg.arg)
    if args.vararg is not None:
        names.add(args.vararg.arg)
    if args.kwarg is not None:
        names.add(args.kwarg.arg)
    return names


def _scope_locals(node: ast.AST) -> set[str]:
    names: set[str] = set()
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        args = node.args
        for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs):
            names.add(arg.arg)
        if args.vararg is not None:
            names.add(args.vararg.arg)
        if args.kwarg is not None:
            names.add(args.kwarg.arg)
    for child in _scope_nodes(node):
        if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
            names.add(child.id)
        elif isinstance(child, ast.arg):
            names.add(child.arg)
        elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(child.name)
    return names


def _scope_nodes(node: ast.AST) -> list[ast.AST]:
    found: list[ast.AST] = []
    stack = list(ast.iter_child_nodes(node))
    while stack:
        child = stack.pop()
        found.append(child)
        if isinstance(child, _SCOPE_NODES):
            continue
        stack.extend(ast.iter_child_nodes(child))
    return found


_CONTAINERS: dict[str, dict[object, str]] = {}


def _import_bound_name(alias: ast.alias) -> str:
    if alias.asname:
        return alias.asname
    return alias.name.split(".", maxsplit=1)[0]


def _has_components_star(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.ImportFrom)
            and node.module == "components"
            and any(alias.name == "*" for alias in node.names)
        ):
            return True
    return False


def _component_dir_bindings(root: Path) -> dict[str, str]:
    components = root / "components"
    if not components.is_dir():
        return {}
    return {
        path.name: path.name
        for path in components.iterdir()
        if path.is_dir() and not path.name.startswith(".")
    }


def _copied_package_bindings(
    tree: ast.AST,
    packages: _PkgTable,
    bindings: _Bindings,
) -> list[tuple[ast.AST, str, str]]:
    copied: list[tuple[ast.AST, str, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            copied.extend(
                (node, name, module)
                for name, module in _bindings_from_target(
                    node.targets, node.value, packages, bindings
                )
            )
        elif isinstance(node, ast.NamedExpr) or (
            isinstance(node, ast.AnnAssign) and node.value is not None
        ):
            value = node.value
            if value is None:
                continue
            copied.extend(
                (node, name, module)
                for name, module in _bindings_from_target([node.target], value, packages, bindings)
            )
        elif isinstance(node, ast.ClassDef):
            copied.extend(
                (node, name, module)
                for name, module in _class_attr_bindings(node, packages, bindings)
            )
        elif isinstance(node, ast.For):
            module = _package_from_iterable(node.iter, packages, bindings)
            if module is not None and isinstance(node.target, ast.Name):
                copied.append((node, node.target.id, module))
        elif isinstance(node, ast.With):
            for item in node.items:
                if item.optional_vars is None:
                    continue
                module = _package_from_context(item.context_expr, packages, bindings)
                if module is not None and isinstance(item.optional_vars, ast.Name):
                    copied.append((node, item.optional_vars.id, module))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            copied.extend(
                (node, name, module)
                for name, module in _default_arg_bindings(node, packages, bindings)
            )
    return copied


def _bindings_from_target(
    targets: list[ast.expr],
    value: ast.expr,
    packages: _PkgTable,
    bindings: _Bindings,
) -> list[tuple[str, str]]:
    if targets and all(isinstance(target, ast.Name) for target in targets):
        module = _resolve_expr_module(value, packages, bindings)
        if module is None:
            return []
        return [(target.id, module) for target in targets if isinstance(target, ast.Name)]
    if len(targets) != 1:
        return []
    target = targets[0]
    if isinstance(target, (ast.Tuple, ast.List)) and isinstance(value, (ast.Tuple, ast.List)):
        if len(target.elts) != len(value.elts):
            return []
        copied: list[tuple[str, str]] = []
        for left, right in zip(target.elts, value.elts, strict=True):
            if isinstance(left, ast.Name):
                module = _resolve_expr_module(right, packages, bindings)
                if module is not None:
                    copied.append((left.id, module))
        return copied
    return []


def _package_from_iterable(
    node: ast.expr,
    packages: _PkgTable,
    bindings: _Bindings,
) -> str | None:
    if isinstance(node, (ast.List, ast.Tuple)) and len(node.elts) == 1:
        return _resolve_expr_module(node.elts[0], packages, bindings)
    return None


def _package_from_context(
    node: ast.expr,
    packages: _PkgTable,
    bindings: _Bindings,
) -> str | None:
    if isinstance(node, ast.Call) and node.args:
        return _resolve_expr_module(node.args[0], packages, bindings)
    return _resolve_expr_module(node, packages, bindings)


def _default_arg_bindings(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    packages: _PkgTable,
    bindings: _Bindings,
) -> list[tuple[str, str]]:
    copied: list[tuple[str, str]] = []
    positional = [*node.args.posonlyargs, *node.args.args]
    defaults = node.args.defaults
    for arg, default in zip(positional[-len(defaults) :], defaults, strict=False):
        module = _resolve_expr_module(default, packages, bindings)
        if module is not None:
            copied.append((arg.arg, module))
    for arg, default in zip(node.args.kwonlyargs, node.args.kw_defaults, strict=True):
        if default is None:
            continue
        module = _resolve_expr_module(default, packages, bindings)
        if module is not None:
            copied.append((arg.arg, module))
    return copied


def _refresh_containers(
    tree: ast.AST,
    packages: _PkgTable,
    bindings: _Bindings,
) -> bool:
    changed = False
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if not isinstance(target, ast.Name):
            continue
        stored = _container_contents(node.value, packages, bindings)
        if stored is None:
            continue
        if _CONTAINERS.get(target.id) != stored:
            _CONTAINERS[target.id] = stored
            changed = True
    return changed


def _container_contents(
    node: ast.expr,
    packages: _PkgTable,
    bindings: _Bindings,
) -> dict[object, str] | None:
    if isinstance(node, (ast.List, ast.Tuple)):
        stored: dict[object, str] = {}
        for index, element in enumerate(node.elts):
            module = _resolve_expr_module(element, packages, bindings)
            if module is not None:
                stored[index] = module
        return stored or None
    if isinstance(node, ast.Dict):
        stored = {}
        for key, value in zip(node.keys, node.values, strict=True):
            if not isinstance(key, ast.Constant):
                continue
            module = _resolve_expr_module(value, packages, bindings)
            if module is not None:
                stored[key.value] = module
        return stored or None
    return None


def _stored_container_module(
    container: ast.expr,
    key: object,
    packages: _PkgTable,
) -> str | None:
    if isinstance(container, ast.Name):
        return _CONTAINERS.get(container.id, {}).get(key)
    return None


def _class_attr_bindings(
    node: ast.ClassDef,
    packages: _PkgTable,
    bindings: _Bindings,
) -> list[tuple[str, str]]:
    copied: list[tuple[str, str]] = []
    for child in node.body:
        if isinstance(child, ast.Assign) and len(child.targets) == 1:
            target = child.targets[0]
            if isinstance(target, ast.Name):
                module = _resolve_expr_module(child.value, packages, bindings)
                if module is not None:
                    copied.append((f"{node.name}.{target.id}", module))
    return copied


def _dynamic_package_module(node: ast.expr, bindings: _Bindings) -> str | None:
    if not isinstance(node, ast.Call):
        return None
    if _callee_kind(node.func, bindings) != "dynamic" or not node.args:
        return None
    first = node.args[0]
    if isinstance(first, ast.Constant) and isinstance(first.value, str) and first.value:
        module = _resolve_dynamic_module(node, first.value)
        if module is not None and (module == "components" or "." not in module):
            return module
    return None


def _resolve_dynamic_module(node: ast.Call, name: str) -> str | None:
    if not name.startswith("."):
        return normalize_module(name)
    package_node = _dynamic_package_arg(node)
    if not isinstance(package_node, ast.Constant) or not isinstance(package_node.value, str):
        return None
    package = normalize_module(package_node.value)
    level = 0
    for character in name:
        if character != ".":
            break
        level += 1
    rest = name[level:]
    bits = package.rsplit(".", level - 1)
    if len(bits) < level:
        return None
    base = bits[0]
    resolved = f"{base}.{rest}" if rest else base
    return normalize_module(resolved)


def _dynamic_package_arg(node: ast.Call) -> ast.expr | None:
    if len(node.args) >= 2:
        return node.args[1]
    for keyword in node.keywords:
        if keyword.arg == "package":
            return keyword.value
    return None


def _resolve_expr_module(
    node: ast.expr,
    packages: _PkgTable,
    bindings: _Bindings,
) -> str | None:
    if isinstance(node, ast.NamedExpr):
        return _resolve_expr_module(node.value, packages, bindings)
    if isinstance(node, ast.Name):
        return packages.lookup(node, node.id)
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        class_module = packages.lookup(node, f"{node.value.id}.{node.attr}")
        if class_module is not None:
            return class_module
    if isinstance(node, ast.Attribute):
        parent = _resolve_expr_module(node.value, packages, bindings)
        if parent is None:
            return None
        return _join_module(parent, node.attr)
    sys_module = _sys_modules_lookup(node, packages)
    if sys_module is not None:
        return sys_module
    scope_module = _scope_mapping_lookup(node, packages)
    if scope_module is not None:
        return scope_module
    mapping_module = _component_mapping_lookup(node, packages, bindings)
    if mapping_module is not None:
        return mapping_module
    if isinstance(node, ast.Call) and _is_getattr_call(node, bindings) and len(node.args) >= 2:
        parent = _resolve_expr_module(node.args[0], packages, bindings)
        attr = node.args[1]
        if parent is not None and isinstance(attr, ast.Constant) and isinstance(attr.value, str):
            return _join_module(parent, attr.value)
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
        stored = _stored_container_module(node.value, node.slice.value, packages)
        if stored is not None:
            return stored
    return _dynamic_package_module(node, bindings)


def _sys_modules_lookup(node: ast.expr, packages: _PkgTable) -> str | None:
    mapping: ast.expr | None = None
    key: ast.expr | None = None
    if isinstance(node, ast.Subscript):
        mapping = node.value
        key = node.slice
    elif (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and node.args
    ):
        mapping = node.func.value
        key = node.args[0]
    if mapping is None or key is None or not _is_sys_modules(mapping, packages):
        return None
    if isinstance(key, ast.Constant) and isinstance(key.value, str):
        return normalize_module(key.value)
    return None


def _is_sys_modules(node: ast.expr, packages: _PkgTable) -> bool:
    if isinstance(node, ast.Name) and (
        node.id in packages.imported_modules or node.id in packages.modules_names
    ):
        return True
    if (
        isinstance(node, ast.Attribute)
        and node.attr == "modules"
        and isinstance(node.value, ast.Name)
        and node.value.id in packages.sys_names
    ):
        return True
    return _is_getattr_sys_modules(node, packages)


def _is_getattr_sys_modules(node: ast.expr, packages: _PkgTable) -> bool:
    if not isinstance(node, ast.Call) or len(node.args) < 2:
        return False
    func = node.func
    is_getattr = (isinstance(func, ast.Name) and func.id == "getattr") or (
        isinstance(func, ast.Attribute) and func.attr == "getattr"
    )
    if not is_getattr:
        return False
    target, attr = node.args[0], node.args[1]
    if not isinstance(target, ast.Name) or target.id not in packages.sys_names:
        return False
    return isinstance(attr, ast.Constant) and attr.value == "modules"


def _is_scope_mapping(node: ast.expr, packages: _PkgTable) -> bool:
    if isinstance(node, ast.Name) and node.id in packages.scope_mapping_names:
        return True
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if not isinstance(func, ast.Name) or func.id not in {"globals", "locals", "vars"}:
        return False
    if func.id == "vars":
        return not node.args
    return True


def _scope_mapping_lookup(node: ast.expr, packages: _PkgTable) -> str | None:
    mapping: ast.expr | None = None
    key: ast.expr | None = None
    if isinstance(node, ast.Subscript):
        mapping = node.value
        key = node.slice
    elif (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and node.args
    ):
        mapping = node.func.value
        key = node.args[0]
    if mapping is None or key is None or not _is_scope_mapping(mapping, packages):
        return None
    if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
        return None
    bound = packages.lookup(node, key.value)
    if bound is not None:
        return bound
    if key.value in packages.component_names or key.value == "components":
        return key.value
    return None


def _scope_mapping_names(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    assignments: list[tuple[str, ast.expr]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assignments.append((target.id, node.value))
        elif (
            isinstance(node, ast.AnnAssign | ast.NamedExpr)
            and isinstance(node.target, ast.Name)
            and node.value is not None
        ):
            assignments.append((node.target.id, node.value))
    changed = True
    while changed:
        changed = False
        for name, value in assignments:
            if name in names:
                continue
            if _is_scope_mapping_value(value, names):
                names.add(name)
                changed = True
    return names


def _is_scope_mapping_value(node: ast.expr, names: set[str]) -> bool:
    if isinstance(node, ast.Name) and node.id in names:
        return True
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if not isinstance(func, ast.Name) or func.id not in {"globals", "locals", "vars"}:
        return False
    if func.id == "vars":
        return not node.args
    return True


def _component_mapping_access(
    mapping: ast.expr,
    key: ast.expr,
    packages: _PkgTable,
    bindings: _Bindings,
) -> ImportRef | None:
    module = _component_mapping_module(mapping, packages, bindings)
    if module is None:
        return None
    lineno = getattr(mapping, "lineno", 0)
    if module == "components":
        return ImportRef(
            module="",
            names=(),
            lineno=lineno,
            unresolved_dynamic=True,
        )
    if isinstance(key, ast.Constant) and isinstance(key.value, str):
        return ImportRef(module=_join_module(module, key.value), names=(), lineno=lineno)
    return ImportRef(
        module="",
        names=(),
        lineno=lineno,
        unresolved_dynamic=True,
    )


def _component_mapping_get(
    node: ast.Call,
    packages: _PkgTable,
    bindings: _Bindings,
) -> ImportRef | None:
    func = node.func
    if not isinstance(func, ast.Attribute) or func.attr != "get" or not node.args:
        return None
    return _component_mapping_access(func.value, node.args[0], packages, bindings)


def _component_mapping_lookup(
    node: ast.expr,
    packages: _PkgTable,
    bindings: _Bindings,
) -> str | None:
    mapping: ast.expr | None = None
    key: ast.expr | None = None
    if isinstance(node, ast.Subscript):
        mapping = node.value
        key = node.slice
    elif (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and node.args
    ):
        mapping = node.func.value
        key = node.args[0]
    if mapping is None or key is None:
        return None
    module = _component_mapping_module(mapping, packages, bindings)
    if module is None:
        return None
    if isinstance(key, ast.Constant) and isinstance(key.value, str):
        return _join_module(module, key.value)
    return None


def _component_mapping_module(
    node: ast.expr,
    packages: _PkgTable,
    bindings: _Bindings,
) -> str | None:
    if isinstance(node, ast.Attribute) and node.attr == "__dict__":
        return _resolve_expr_module(node.value, packages, bindings)
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "vars"
        and node.args
    ):
        return _resolve_expr_module(node.args[0], packages, bindings)
    return None


def _join_module(parent: str, attr: str) -> str:
    if parent == "components":
        return attr
    return f"{parent}.{attr}"


def _sensitive_leak_refs(
    tree: ast.AST,
    bindings: _Bindings,
    refs: list[ImportRef],
    root: Path,
    packages: _PkgTable | None = None,
) -> list[ImportRef]:
    if packages is None:
        packages = _package_bindings(tree, bindings, refs, root)
    sys_modules_names, sys_names, imported_modules_names = _sys_modules_names(tree)
    parents = _parent_map(tree)
    leaked: list[ImportRef] = []
    seen: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.expr):
            continue
        if not _is_sensitive_expr(node, packages, bindings, sys_modules_names, sys_names):
            continue
        parent = parents.get(node)
        if _allowed_sensitive_use(
            node,
            parent,
            parents,
            bindings,
            packages,
            sys_modules_names,
            sys_names,
            imported_modules_names,
        ):
            continue
        marker = id(node)
        if marker in seen:
            continue
        seen.add(marker)
        leaked.append(
            ImportRef(
                module="",
                names=(),
                lineno=getattr(node, "lineno", 0),
                dynamic=True,
                module_escape=True,
            )
        )
    if not leaked:
        return leaked
    first = min(leaked, key=lambda ref: ref.lineno)
    return [first]


def _is_sensitive_expr(
    node: ast.expr,
    packages: _PkgTable,
    bindings: _Bindings,
    sys_modules_names: set[str],
    sys_names: set[str],
) -> bool:
    if isinstance(node, ast.Name):
        if not isinstance(node.ctx, ast.Load):
            return False
        bound = packages.lookup(node, node.id)
        if bound is not None and _is_component_binding(bound, packages):
            return True
        shadowed = packages.is_param_name(node, node.id)
        if not shadowed and (node.id in sys_names or node.id in sys_modules_names):
            return True
        if not shadowed and (
            node.id in bindings.importlib_names
            or node.id in bindings.builtins_names
            or node.id in bindings.util_names
            or node.id in bindings.machinery_names
            or node.id in bindings.loader_names
        ):
            return True
        if node.id == "__builtins__":
            return True
        return node.id in bindings.dynamic_names or node.id in bindings.tainted_names
    if isinstance(node, ast.Attribute):
        if node.attr in _DYNAMIC_FUNCS or node.attr == "__call__":
            return _is_dynamic_func_value(node, bindings) or node.attr in _DYNAMIC_FUNCS
        if _is_util_expr(node, bindings) or _is_machinery_expr(node, bindings):
            return True
        if _is_loader_attr(node, bindings):
            return True
        if _is_sys_modules_attr(node, sys_names):
            return True
        resolved = _resolve_expr_module(node, packages, bindings)
        return resolved is not None and _is_component_binding(resolved, packages)
    if isinstance(node, ast.Call):
        if _callee_kind(node.func, bindings) is not None:
            return True
        if _is_getattr_sys_modules(node, packages):
            return True
        resolved = _resolve_expr_module(node, packages, bindings)
        return resolved is not None and _is_component_binding(resolved, packages)
    if isinstance(node, ast.Subscript):
        resolved = _resolve_expr_module(node, packages, bindings)
        return resolved is not None and _is_component_binding(resolved, packages)
    return False


def _is_component_binding(module: str, packages: _PkgTable) -> bool:
    if module == "components":
        return True
    normalized = normalize_module(module)
    return "." not in normalized and normalized in packages.component_names


def _allowed_sensitive_use(
    node: ast.expr,
    parent: ast.AST | None,
    parents: dict[ast.AST, ast.AST],
    bindings: _Bindings,
    packages: _PkgTable,
    sys_modules_names: set[str],
    sys_names: set[str],
    imported_modules_names: set[str],
) -> bool:
    if parent is None or isinstance(parent, ast.Expr):
        return True
    if isinstance(parent, ast.Attribute) and parent.value is node:
        return True
    if isinstance(parent, ast.Call) and parent.func is node:
        return True
    if isinstance(parent, ast.Assign) and parent.value is node:
        return all(isinstance(target, ast.Name) for target in parent.targets)
    if isinstance(parent, ast.AnnAssign) and parent.value is node:
        return isinstance(parent.target, ast.Name)
    if isinstance(parent, ast.NamedExpr) and parent.value is node:
        return True
    if isinstance(parent, ast.Subscript) and parent.value is node:
        if _is_builtins_mapping_source(node, bindings):
            return True
        return _is_handled_sys_modules_access(
            node,
            parent.slice,
            imported_modules_names,
            sys_names,
            sys_modules_names,
            packages,
        )
    if isinstance(parent, ast.Call) and node in parent.args:
        return _handled_call_argument(parent, node, bindings)
    if isinstance(parent, ast.keyword):
        call = parents.get(parent)
        return isinstance(call, ast.Call) and _handled_keyword_argument(call, parent, bindings)
    return False


def _handled_call_argument(call: ast.Call, node: ast.expr, bindings: _Bindings) -> bool:
    if not call.args or call.args[0] is not node:
        return False
    if _is_getattr_call(call, bindings):
        return True
    return isinstance(call.func, ast.Name) and call.func.id == "vars"


def _handled_keyword_argument(
    call: ast.Call,
    keyword: ast.keyword,
    bindings: _Bindings,
) -> bool:
    if keyword.arg != "package":
        return False
    return _callee_kind(call.func, bindings) is not None


def _is_handled_sys_modules_access(
    node: ast.expr,
    key: ast.expr,
    imported_modules_names: set[str],
    sys_names: set[str],
    sys_modules_names: set[str],
    packages: _PkgTable,
) -> bool:
    if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
        return False
    if isinstance(node, ast.Name) and (
        node.id in imported_modules_names or node.id in sys_modules_names
    ):
        return True
    if _is_getattr_sys_modules(node, packages):
        return True
    return _is_sys_modules_attr(node, sys_names)


def _unresolved_mapping_access(node: ast.expr, packages: _PkgTable) -> bool:
    mapping: ast.expr | None = None
    key: ast.expr | None = None
    if isinstance(node, ast.Subscript):
        mapping = node.value
        key = node.slice
    elif (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and node.args
    ):
        mapping = node.func.value
        key = node.args[0]
    if mapping is None or key is None:
        return False
    if not (_is_scope_mapping(mapping, packages) or _is_sys_modules(mapping, packages)):
        return False
    return not (isinstance(key, ast.Constant) and isinstance(key.value, str))


def _bind_call_arguments(tree: ast.AST, packages: _PkgTable, bindings: _Bindings) -> bool:
    changed = False
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        function = packages.callables.get(node.func.id)
        if function is None:
            continue
        params = [*function.args.posonlyargs, *function.args.args]
        scope = packages.scoped.setdefault(id(function), {})
        for param, arg in zip(params, node.args, strict=False):
            module = _resolve_expr_module(arg, packages, bindings)
            if module is None:
                continue
            if param.arg not in scope:
                scope[param.arg] = module
                packages.locals.setdefault(id(function), set()).add(param.arg)
                changed = True
    return changed


def _callable_index(
    tree: ast.AST,
) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda]:
    found: dict[str, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            found.setdefault(node.name, node)
        elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Lambda):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    found.setdefault(target.id, node.value)
    return found


def _is_sys_modules_attr(node: ast.expr, sys_names: set[str]) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "modules"
        and isinstance(node.value, ast.Name)
        and node.value.id in sys_names
    )


def _sys_modules_names(tree: ast.AST) -> tuple[set[str], set[str], set[str]]:
    sys_names: set[str] = set()
    imported_modules_names: set[str] = set()
    modules_names: set[str] = set()
    assignments: list[tuple[str, ast.expr]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "sys":
                    sys_names.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module == "sys":
            for alias in node.names:
                if alias.name == "modules":
                    bound = alias.asname or alias.name
                    imported_modules_names.add(bound)
                    modules_names.add(bound)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assignments.append((target.id, node.value))
        elif (
            isinstance(node, ast.AnnAssign | ast.NamedExpr)
            and isinstance(node.target, ast.Name)
            and node.value is not None
        ):
            assignments.append((node.target.id, node.value))
    changed = True
    while changed:
        changed = False
        for name, value in assignments:
            if isinstance(value, ast.Name) and value.id in sys_names and name not in sys_names:
                sys_names.add(name)
                changed = True
            if name in modules_names:
                continue
            if (
                (isinstance(value, ast.Name) and value.id in modules_names)
                or _is_sys_modules_attr(value, sys_names)
                or _is_getattr_sys_modules_value(value, sys_names)
            ):
                modules_names.add(name)
                changed = True
    return modules_names, sys_names, imported_modules_names


def _is_getattr_sys_modules_value(node: ast.expr, sys_names: set[str]) -> bool:
    if not isinstance(node, ast.Call) or len(node.args) < 2:
        return False
    func = node.func
    is_getattr = (isinstance(func, ast.Name) and func.id == "getattr") or (
        isinstance(func, ast.Attribute) and func.attr == "getattr"
    )
    if not is_getattr:
        return False
    target, attr = node.args[0], node.args[1]
    if not isinstance(target, ast.Name) or target.id not in sys_names:
        return False
    return isinstance(attr, ast.Constant) and attr.value == "modules"


def _operator_access_refs(
    tree: ast.AST,
    bindings: _Bindings,
    packages: _PkgTable,
    loaders: _NameLoaders,
) -> list[ImportRef]:
    operator_names, attrgetter_names, methodcaller_names = _operator_names(tree)
    tainted_names, tainted_attrs = _tainted_string_bindings(tree)
    refs: list[ImportRef] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if not _is_operator_accessor(
            node.func, operator_names, attrgetter_names, methodcaller_names
        ):
            continue
        if _operator_call_touches_import(
            node, bindings, packages, loaders
        ) or _attrgetter_touches_globals(
            node, operator_names, attrgetter_names, tainted_names, tainted_attrs
        ):
            refs.append(
                ImportRef(
                    module="",
                    names=(),
                    lineno=node.lineno,
                    dynamic=True,
                    unresolved_dynamic=True,
                )
            )
    return refs


def _operator_names(tree: ast.AST) -> tuple[set[str], set[str], set[str]]:
    operator_names = {"operator"}
    attrgetter_names = {"attrgetter"}
    methodcaller_names = {"methodcaller"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "operator":
                    operator_names.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module == "operator":
            for alias in node.names:
                bound = alias.asname or alias.name
                if alias.name == "attrgetter":
                    attrgetter_names.add(bound)
                elif alias.name == "methodcaller":
                    methodcaller_names.add(bound)
    return operator_names, attrgetter_names, methodcaller_names


def _is_operator_accessor(
    node: ast.expr,
    operator_names: set[str],
    attrgetter_names: set[str],
    methodcaller_names: set[str],
) -> bool:
    if isinstance(node, ast.Name):
        return node.id in attrgetter_names or node.id in methodcaller_names
    return (
        isinstance(node, ast.Attribute)
        and node.attr in {"attrgetter", "methodcaller"}
        and isinstance(node.value, ast.Name)
        and node.value.id in operator_names
    )


def _is_attrgetter_call(
    node: ast.expr,
    operator_names: set[str],
    attrgetter_names: set[str],
) -> bool:
    if isinstance(node, ast.Name):
        return node.id in attrgetter_names
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "attrgetter"
        and isinstance(node.value, ast.Name)
        and node.value.id in operator_names
    )


def _attr_path_has_globals(value: str) -> bool:
    return any(segment == "__globals__" for segment in value.split("."))


def _attrgetter_touches_globals(
    node: ast.Call,
    operator_names: set[str],
    attrgetter_names: set[str],
    tainted_names: dict[str, set[str]],
    tainted_attrs: dict[str, set[str]],
) -> bool:
    if not _is_attrgetter_call(node.func, operator_names, attrgetter_names):
        return False
    for arg in node.args:
        for value in _resolved_strings(arg, tainted_names, tainted_attrs):
            if _attr_path_has_globals(value):
                return True
    return False


_DANGEROUS_LOADER_METHODS = frozenset(
    {
        "resolve_name",
        "get_loader",
        "find_loader",
        "iter_modules",
        "walk_packages",
        "run_module",
        "run_path",
        "zipimporter",
        "patch",
        "locate",
        "safeimport",
        "resolve",
        "render_doc",
        "importfile",
        "files",
        "read_text",
        "read_binary",
        "contents",
        "open_text",
        "open_binary",
        "is_resource",
        "as_file",
        "loads",
        "load",
        "Unpickler",
        "dictConfig",
        "fileConfig",
        "listen",
        "import_module",
        "__import__",
        "eval",
        "exec",
        "compile",
        "getattr",
        "help",
        "find_spec",
        "modules",
        "__globals__",
    }
)


def _operator_call_touches_import(
    node: ast.Call,
    bindings: _Bindings,
    packages: _PkgTable,
    loaders: _NameLoaders,
) -> bool:
    if node.args:
        first = node.args[0]
        if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
            return True
        if first.value in _DANGEROUS_LOADER_METHODS or first.value in _DYNAMIC_FUNCS:
            return True
    for arg in node.args:
        if isinstance(arg, ast.Constant) and arg.value in _DYNAMIC_FUNCS:
            return True
        if _is_importlib_expr(arg, bindings) or _is_builtins_expr(arg, bindings):
            return True
        if _is_name_loader_module_handle(arg, loaders, packages) or _is_name_loader_func_handle(
            arg, loaders, packages
        ):
            return True
        if isinstance(arg, ast.Name) and (
            arg.id in bindings.dynamic_names
            or arg.id in bindings.tainted_names
            or arg.id in bindings.getattr_names
            or arg.id in {"eval", "exec", "compile", "help"}
        ):
            return True
    return False


def _partial_wrapper_refs(
    tree: ast.AST,
    bindings: _Bindings,
    packages: _PkgTable,
    loaders: _NameLoaders,
) -> list[ImportRef]:
    functools_names, partial_names = _functools_partial_names(tree)
    refs: list[ImportRef] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not _is_partial_call(
            node.func, functools_names, partial_names
        ):
            continue
        wrapped = node.args[0] if node.args else None
        if wrapped is None:
            for keyword in node.keywords:
                if keyword.arg in {"func", "function"}:
                    wrapped = keyword.value
                    break
        if wrapped is None or _is_dangerous_callable(wrapped, bindings, packages, loaders):
            refs.append(_unresolved_ref(node.lineno))
    return refs


def _functools_partial_names(tree: ast.AST) -> tuple[set[str], set[str]]:
    functools_names = {"functools"}
    partial_names = {"partial"}
    assignments: list[tuple[str, ast.expr]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "functools":
                    functools_names.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module == "functools":
            for alias in node.names:
                if alias.name in {"partial", "*"}:
                    partial_names.add(alias.asname or alias.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assignments.append((target.id, node.value))
        elif (
            isinstance(node, ast.AnnAssign | ast.NamedExpr)
            and isinstance(node.target, ast.Name)
            and node.value is not None
        ):
            assignments.append((node.target.id, node.value))
    changed = True
    while changed:
        changed = False
        for name, value in assignments:
            if (
                isinstance(value, ast.Name)
                and value.id in functools_names
                and name not in functools_names
            ):
                functools_names.add(name)
                changed = True
            if name in partial_names:
                continue
            if (isinstance(value, ast.Name) and value.id in partial_names) or (
                isinstance(value, ast.Attribute)
                and value.attr == "partial"
                and isinstance(value.value, ast.Name)
                and value.value.id in functools_names
            ):
                partial_names.add(name)
                changed = True
    return functools_names, partial_names


def _is_partial_call(
    node: ast.expr,
    functools_names: set[str],
    partial_names: set[str],
) -> bool:
    if isinstance(node, ast.Name):
        return node.id in partial_names
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "partial"
        and isinstance(node.value, ast.Name)
        and node.value.id in functools_names
    )


def _is_dangerous_callable(
    node: ast.expr,
    bindings: _Bindings,
    packages: _PkgTable,
    loaders: _NameLoaders,
) -> bool:
    if _callee_kind(node, bindings) is not None:
        return True
    if _is_name_loader_func_handle(node, loaders, packages) or _is_name_loader_module_handle(
        node, loaders, packages
    ):
        return True
    if isinstance(node, ast.Name) and (
        node.id in bindings.getattr_names
        or node.id in bindings.dynamic_names
        or node.id in {"eval", "exec", "compile", "help", "getattr"}
    ):
        return True
    return isinstance(node, ast.Attribute) and node.attr in _DANGEROUS_LOADER_METHODS


_DYNAMIC_CODE = frozenset({"eval", "exec", "compile", "help"})


def _dynamic_code_refs(
    tree: ast.AST,
    bindings: _Bindings,
    packages: _PkgTable | None = None,
) -> list[ImportRef]:
    refs: list[ImportRef] = []
    parents = _parent_map(tree)
    code_names = _dynamic_code_names(tree, packages, parents)
    for node in ast.walk(tree):
        import_hit = isinstance(node, ast.ImportFrom) and _imports_dynamic_code(node)
        call_hit = isinstance(node, ast.Call) and _is_dynamic_code_callee(
            node.func, bindings, code_names, packages, parents
        )
        name_hit = (
            isinstance(node, ast.Name)
            and node.id in code_names
            and isinstance(node.ctx, ast.Load)
            and not _dynamic_code_name_shadowed(node, packages, parents)
        )
        if import_hit or call_hit or name_hit:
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


def _imports_dynamic_code(node: ast.ImportFrom) -> bool:
    if node.module != "builtins":
        return False
    return any(alias.name == "*" or alias.name in _DYNAMIC_CODE for alias in node.names)


def _dynamic_code_names(
    tree: ast.AST,
    packages: _PkgTable | None = None,
    parents: dict[ast.AST, ast.AST] | None = None,
) -> set[str]:
    names = set(_DYNAMIC_CODE)
    assignments: list[tuple[str, ast.expr]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "builtins":
            for alias in node.names:
                if alias.name == "*":
                    names.update(_DYNAMIC_CODE)
                    continue
                if alias.name in _DYNAMIC_CODE:
                    names.add(alias.asname or alias.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assignments.append((target.id, node.value))
        elif (
            isinstance(node, ast.AnnAssign | ast.NamedExpr)
            and isinstance(node.target, ast.Name)
            and node.value is not None
        ):
            assignments.append((node.target.id, node.value))
    changed = True
    while changed:
        changed = False
        for name, value in assignments:
            if name in names:
                continue
            if isinstance(value, ast.Name) and value.id in names:
                if _dynamic_code_name_shadowed(value, packages, parents):
                    continue
                names.add(name)
                changed = True
    return names


_BUILTINS_GUARDED = frozenset(
    {"__import__", "eval", "exec", "compile", "getattr", "vars", "globals", "locals", "help"}
)


def _builtins_access_refs(tree: ast.AST, bindings: _Bindings) -> list[ImportRef]:
    refs: list[ImportRef] = []
    parents = _parent_map(tree)
    for node in ast.walk(tree):
        guarded = False
        lineno = getattr(node, "lineno", 0)
        if isinstance(node, ast.Attribute) and node.attr in _BUILTINS_GUARDED:
            guarded = _is_builtins_expr(node.value, bindings)
        elif (
            isinstance(node, ast.Call)
            and _is_getattr_call(node, bindings)
            and node.args
            and _is_builtins_expr(node.args[0], bindings)
        ):
            if len(node.args) < 2:
                guarded = True
            else:
                attr = node.args[1]
                guarded = not (
                    isinstance(attr, ast.Constant) and attr.value not in _BUILTINS_GUARDED
                )
        elif isinstance(node, ast.Subscript) and _is_builtins_mapping(node.value, bindings):
            guarded = _guarded_mapping_key(node.slice)
        elif isinstance(node, ast.Call) and _is_builtins_mapping_get(node, bindings):
            guarded = _guarded_mapping_key(node.args[0]) if node.args else True
        elif isinstance(node, ast.expr) and _is_builtins_dict_expr(node, bindings):
            if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
                guarded = False
            else:
                guarded = not _allowed_builtins_dict_use(node, parents.get(node), parents)
        elif (
            isinstance(node, ast.Attribute)
            and node.attr in _BUILTINS_DICT_ATTRS
            and node.attr != "get"
            and isinstance(node.value, ast.Name)
            and node.value.id == "__builtins__"
        ):
            guarded = True
        if guarded:
            refs.append(
                ImportRef(
                    module="",
                    names=(),
                    lineno=lineno,
                    dynamic=True,
                    unresolved_dynamic=True,
                )
            )
    return refs


def _guarded_mapping_key(key: ast.expr) -> bool:
    if isinstance(key, ast.Constant) and isinstance(key.value, str):
        return key.value in _BUILTINS_GUARDED
    return True


def _is_builtins_mapping(node: ast.expr, bindings: _Bindings) -> bool:
    if isinstance(node, ast.Name) and (
        node.id in bindings.mapping_names or node.id == "__builtins__"
    ):
        return True
    if _is_builtins_expr(node, bindings):
        return True
    if isinstance(node, ast.Attribute) and node.attr == "__dict__":
        return _is_builtins_expr(node.value, bindings)
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "vars"
        and bool(node.args)
        and _is_builtins_expr(node.args[0], bindings)
    )


def _is_builtins_mapping_source(node: ast.expr, bindings: _Bindings) -> bool:
    if isinstance(node, ast.Name) and (
        node.id in bindings.builtins_mapping_names or node.id == "__builtins__"
    ):
        return True
    if isinstance(node, ast.Attribute) and node.attr == "__dict__":
        return _is_builtins_expr(node.value, bindings)
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "vars"
        and bool(node.args)
        and _is_builtins_expr(node.args[0], bindings)
    )


def _is_builtins_dict_expr(node: ast.expr, bindings: _Bindings) -> bool:
    return _is_builtins_mapping_source(node, bindings)


def _allowed_builtins_dict_use(
    node: ast.expr,
    parent: ast.AST | None,
    parents: dict[ast.AST, ast.AST],
) -> bool:
    if isinstance(parent, ast.Subscript) and parent.value is node:
        return True
    if isinstance(parent, ast.Attribute) and parent.value is node and parent.attr == "get":
        call = parents.get(parent)
        return isinstance(call, ast.Call) and call.func is parent
    if isinstance(parent, ast.Assign) and parent.value is node:
        return all(isinstance(target, ast.Name) for target in parent.targets)
    if isinstance(parent, ast.AnnAssign) and parent.value is node:
        return isinstance(parent.target, ast.Name)
    return isinstance(parent, ast.NamedExpr) and parent.value is node


def _is_builtins_mapping_get(node: ast.Call, bindings: _Bindings) -> bool:
    func = node.func
    return (
        isinstance(func, ast.Attribute)
        and func.attr == "get"
        and _is_builtins_mapping(func.value, bindings)
    )


def _is_dynamic_code_callee(
    node: ast.expr,
    bindings: _Bindings,
    code_names: set[str],
    packages: _PkgTable | None = None,
    parents: dict[ast.AST, ast.AST] | None = None,
) -> bool:
    if isinstance(node, ast.Name) and node.id in code_names:
        return not _dynamic_code_name_shadowed(node, packages, parents)
    return (
        isinstance(node, ast.Attribute)
        and node.attr in _DYNAMIC_CODE
        and _is_builtins_expr(node.value, bindings)
    )


def _dynamic_code_name_shadowed(
    node: ast.Name,
    packages: _PkgTable | None,
    parents: dict[ast.AST, ast.AST] | None = None,
) -> bool:
    if packages is None or node.id != "help":
        return False
    header_owner = _help_header_owner(node, parents)
    if header_owner is not None:
        return _help_shadowed_in_enclosing_scope(header_owner, packages)
    outer_comp = _help_comprehension_outer_iter_owner(node, parents)
    if outer_comp is not None:
        return _help_shadowed_in_enclosing_scope(outer_comp, packages)
    if _help_is_prebind_assignment_rhs(node, parents):
        return _help_already_bound_in_scope(node, packages, parents)
    scope_id = packages.node_scope.get(id(node))
    if scope_id is None:
        return False
    scope_node = packages.scope_nodes.get(scope_id)
    if isinstance(scope_node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
        return _help_comprehension_binding_is_safe(scope_node, packages, parents)
    if not isinstance(scope_node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        return False
    return packages.is_param_name(node, node.id) or packages.is_local_name(node, node.id)


def _help_header_owner(
    node: ast.AST,
    parents: dict[ast.AST, ast.AST] | None,
) -> ast.AST | None:
    if parents is None:
        return None
    current: ast.AST = node
    while current in parents:
        parent = parents[current]
        if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if (
                current in parent.decorator_list
                or current is parent.returns
                or current is parent.args
            ):
                return parent
            if isinstance(current, ast.arg) and current.annotation is not None:
                return parent
        if isinstance(parent, ast.arguments) and (
            current in parent.defaults
            or current in parent.kw_defaults
            or isinstance(current, ast.arg)
        ):
            owner = parents.get(parent)
            if isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                return owner
        if isinstance(parent, ast.Lambda) and current is parent.args:
            return parent
        if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            return None
        current = parent
    return None


def _help_comprehension_outer_iter_owner(
    node: ast.AST,
    parents: dict[ast.AST, ast.AST] | None,
) -> ast.AST | None:
    if parents is None:
        return None
    current: ast.AST = node
    while current in parents:
        parent = parents[current]
        if isinstance(parent, ast.comprehension) and current is parent.iter:
            owner = parents.get(parent)
            if (
                isinstance(owner, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp))
                and owner.generators
                and owner.generators[0] is parent
            ):
                return owner
            return None
        if isinstance(parent, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            return None
        current = parent
    return None


def _help_is_prebind_assignment_rhs(
    node: ast.AST,
    parents: dict[ast.AST, ast.AST] | None,
) -> bool:
    if parents is None:
        return False
    current: ast.AST = node
    while current in parents:
        parent = parents[current]
        if isinstance(parent, ast.Assign) and current is parent.value:
            return any(_target_binds_help(target) for target in parent.targets)
        if isinstance(parent, (ast.AnnAssign, ast.NamedExpr)) and current is parent.value:
            return _target_binds_help(parent.target)
        if isinstance(parent, ast.stmt):
            return False
        current = parent
    return False


def _target_binds_help(node: ast.expr) -> bool:
    if isinstance(node, ast.Name):
        return node.id == "help"
    if isinstance(node, (ast.Tuple, ast.List)):
        return any(_target_binds_help(elt) for elt in node.elts)
    return False


def _help_already_bound_in_scope(
    node: ast.Name,
    packages: _PkgTable,
    parents: dict[ast.AST, ast.AST] | None,
) -> bool:
    if packages.is_param_name(node, "help"):
        header_owner = _help_header_owner(node, parents)
        if header_owner is None:
            return True
    scope_id = packages.node_scope.get(id(node))
    scope_node = packages.scope_nodes.get(scope_id) if scope_id is not None else None
    if not isinstance(scope_node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        return False
    assign = _enclosing_help_assignment(node, parents)
    if assign is None:
        return False
    for child in ast.walk(scope_node):
        if child is assign:
            return False
        if isinstance(child, ast.Assign) and any(_target_binds_help(t) for t in child.targets):
            return True
        if isinstance(child, (ast.AnnAssign, ast.NamedExpr)) and _target_binds_help(child.target):
            return True
    return False


def _enclosing_help_assignment(
    node: ast.AST,
    parents: dict[ast.AST, ast.AST] | None,
) -> ast.AST | None:
    if parents is None:
        return None
    current: ast.AST = node
    while current in parents:
        parent = parents[current]
        if isinstance(parent, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
            return parent
        current = parent
    return None


def _help_shadowed_in_enclosing_scope(owner: ast.AST, packages: _PkgTable) -> bool:
    scope_id = packages.parent.get(id(owner))
    while scope_id is not None:
        scope_node = packages.scope_nodes.get(scope_id)
        if isinstance(scope_node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            params = packages.params.get(scope_id, set())
            locals_ = packages.locals.get(scope_id, set())
            if "help" in params or "help" in locals_:
                return True
        scope_id = packages.parent.get(scope_id)
    return False


def _help_comprehension_binding_is_safe(
    scope_node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp,
    packages: _PkgTable,
    parents: dict[ast.AST, ast.AST] | None,
) -> bool:
    if not scope_node.generators:
        return False
    target = scope_node.generators[0].target
    if not _target_binds_help(target):
        return False
    iter_node = scope_node.generators[0].iter
    for child in ast.walk(iter_node):
        if (
            isinstance(child, ast.Name)
            and child.id == "help"
            and isinstance(child.ctx, ast.Load)
            and not _dynamic_code_name_shadowed(child, packages, parents)
        ):
            return False
    return True


def _module_mapping_value_refs(
    tree: ast.AST,
    bindings: _Bindings,
    refs: list[ImportRef],
    root: Path,
    packages: _PkgTable | None = None,
) -> list[ImportRef]:
    if packages is None:
        packages = _package_bindings(tree, bindings, refs, root)
    parents = _parent_map(tree)
    leaked: list[ImportRef] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.expr) or not _is_module_mapping_value(node, packages, bindings):
            continue
        parent = parents.get(node)
        if isinstance(parent, ast.Subscript) and parent.value is node:
            continue
        if isinstance(parent, ast.Attribute) and parent.value is node and parent.attr == "get":
            continue
        leaked.append(
            ImportRef(
                module="",
                names=(),
                lineno=getattr(node, "lineno", 0),
                dynamic=True,
                unresolved_dynamic=True,
            )
        )
    return leaked


def _is_module_mapping_value(
    node: ast.expr,
    packages: _PkgTable,
    bindings: _Bindings,
) -> bool:
    if isinstance(node, ast.Attribute) and node.attr == "__dict__":
        module = _resolve_expr_module(node.value, packages, bindings)
        return module is not None and _is_component_binding(module, packages)
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "vars"
        and node.args
    ):
        module = _resolve_expr_module(node.args[0], packages, bindings)
        return module is not None and _is_component_binding(module, packages)
    return False


_PKGUTIL = "pkgutil"
_RUNPY = "runpy"
_ZIPIMPORT = "zipimport"
_UNITTEST = "unittest"
_UNITTEST_MOCK = "unittest.mock"
_MOCK = "mock"
_PYDOC = "pydoc"
_PICKLE = "pickle"
_PICKLE_C = "_pickle"
_LOGGING = "logging"
_LOGGING_CONFIG = "logging.config"
_IMPORTLIB_RESOURCES = "importlib.resources"
_PKGUTIL_NAME_FUNCS = frozenset({"resolve_name", "get_loader", "find_loader"})
_PKGUTIL_PATH_FUNCS = frozenset({"iter_modules", "walk_packages"})
_MOCK_PATCH_FUNCS = frozenset({"patch"})
_MOCK_PATCH_ATTRS = frozenset({"object", "dict", "multiple"})
_MOCK_PATCH_HANDLE_ATTRS = _MOCK_PATCH_ATTRS | frozenset({"stopall"})
_PYDOC_FUNCS = frozenset({"locate", "safeimport", "resolve", "render_doc", "importfile"})
_RESOURCES_FUNCS = frozenset(
    {
        "files",
        "path",
        "read_text",
        "read_binary",
        "contents",
        "open_text",
        "open_binary",
        "is_resource",
        "as_file",
    }
)
_PICKLE_FUNCS = frozenset({"loads", "load", "Unpickler"})
_LOGGING_CONFIG_FUNCS = frozenset({"dictConfig", "fileConfig", "listen"})


@dataclass
class _NameLoaders:
    pkgutil_names: set[str]
    runpy_names: set[str]
    zipimport_names: set[str]
    mock_module_names: set[str]
    unittest_names: set[str]
    pkgutil_funcs: set[str]
    pkgutil_path_funcs: set[str]
    runpy_funcs: set[str]
    zipimport_funcs: set[str]
    mock_patch_names: set[str]
    pydoc_names: set[str]
    pydoc_funcs: set[str]
    resources_names: set[str]
    resources_funcs: set[str]
    importlib_names: set[str]
    pickle_names: set[str]
    pickle_funcs: set[str]
    logging_names: set[str]
    logging_config_names: set[str]
    logging_config_funcs: set[str]
    dict_config_names: set[str]


_LOADER_IMPORT_ROOTS = (
    "importlib",
    "pkgutil",
    "runpy",
    "zipimport",
    "pydoc",
    "importlib.resources",
    "pickle",
    "_pickle",
    "logging.config",
    "unittest",
    "mock",
)
_ALLOWED_LOADER_SUBMODULES = frozenset(
    {
        "unittest.mock",
        "importlib.util",
        "importlib.machinery",
        "importlib.resources",
        "logging.config",
    }
)


def _is_loader_import_module(module: str) -> bool:
    return any(module == root or module.startswith(f"{root}.") for root in _LOADER_IMPORT_ROOTS)


def _loader_import_module_is_allowed(module: str) -> bool:
    return module in _LOADER_IMPORT_ROOTS or module in _ALLOWED_LOADER_SUBMODULES


def _loader_import_is_unsafe(module: str) -> bool:
    return _is_loader_import_module(module) and not _loader_import_module_is_allowed(module)


def _loader_import_allowlist(module: str) -> frozenset[str]:
    if module == "importlib":
        return frozenset({"import_module", "util", "machinery", "resources"})
    if module == "importlib.util":
        return _UTIL_LOADERS
    if module == "importlib.machinery":
        return _MACHINERY_LOADERS
    if module == "pkgutil":
        return _PKGUTIL_NAME_FUNCS | _PKGUTIL_PATH_FUNCS
    if module == "runpy":
        return frozenset({"run_module", "run_path"})
    if module == "zipimport":
        return frozenset({"zipimporter"})
    if module == "pydoc":
        return _PYDOC_FUNCS
    if module == "importlib.resources":
        return _RESOURCES_FUNCS
    if module == "logging.config":
        return frozenset({"dictConfig"})
    if module == "unittest":
        return frozenset({"mock", "TestCase"})
    if module in {"unittest.mock", "mock"}:
        return frozenset({"patch"})
    return frozenset()


def _loader_import_from_is_unsafe(node: ast.ImportFrom, path: Path | None, root: Path) -> bool:
    resolved = node.module
    if path is not None and node.level:
        file_module, is_package = module_path_for(path, root)
        resolved = _resolve_import_from(node, file_module, is_package)
    if resolved is None or not _is_loader_import_module(resolved):
        return False
    if _loader_import_is_unsafe(resolved):
        return True
    allow = _loader_import_allowlist(resolved)
    return any(alias.name == "*" or alias.name not in allow for alias in node.names)


def _name_loader_refs(
    tree: ast.AST,
    root: Path,
    loaders: _NameLoaders | None = None,
    path: Path | None = None,
) -> list[ImportRef]:
    if loaders is None:
        loaders = _collect_name_loaders(tree)
    component_names = set(_component_dir_bindings(root))
    source_component = _source_component_name(path, root) if path is not None else None
    refs: list[ImportRef] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and _loader_import_from_is_unsafe(node, path, root):
            refs.append(_unresolved_ref(node.lineno))
            continue
        if isinstance(node, ast.Import) and any(
            _loader_import_is_unsafe(alias.name) for alias in node.names
        ):
            refs.append(_unresolved_ref(node.lineno))
            continue
        if not isinstance(node, ast.Call):
            continue
        kind = _name_loader_call_kind(node.func, loaders)
        if kind is None:
            continue
        if kind == "unconditional" or not _name_loader_target_is_safe(
            node, kind, component_names, source_component
        ):
            refs.append(
                ImportRef(
                    module="",
                    names=(),
                    lineno=node.lineno,
                    dynamic=True,
                    unresolved_dynamic=True,
                )
            )
    return refs


def _collect_name_loaders(tree: ast.AST) -> _NameLoaders:
    loaders = _NameLoaders(
        pkgutil_names=set(),
        runpy_names=set(),
        zipimport_names=set(),
        mock_module_names=set(),
        unittest_names=set(),
        pkgutil_funcs=set(),
        pkgutil_path_funcs=set(),
        runpy_funcs=set(),
        zipimport_funcs=set(),
        mock_patch_names=set(),
        pydoc_names=set(),
        pydoc_funcs=set(),
        resources_names=set(),
        resources_funcs=set(),
        importlib_names={_IMPORTLIB},
        pickle_names=set(),
        pickle_funcs=set(),
        logging_names=set(),
        logging_config_names=set(),
        logging_config_funcs=set(),
        dict_config_names=set(),
    )
    assignments: list[tuple[str, ast.expr]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name.split(".", maxsplit=1)[0]
                if alias.name == _PKGUTIL:
                    loaders.pkgutil_names.add(alias.asname or alias.name)
                elif alias.name == _RUNPY:
                    loaders.runpy_names.add(alias.asname or alias.name)
                elif alias.name == _ZIPIMPORT:
                    loaders.zipimport_names.add(alias.asname or alias.name)
                elif alias.name == _UNITTEST:
                    loaders.unittest_names.add(bound)
                elif alias.name == _UNITTEST_MOCK:
                    if alias.asname:
                        loaders.mock_module_names.add(alias.asname)
                    else:
                        loaders.unittest_names.add(_UNITTEST)
                elif alias.name == _MOCK:
                    loaders.mock_module_names.add(alias.asname or alias.name)
                elif alias.name == _IMPORTLIB:
                    loaders.importlib_names.add(alias.asname or alias.name)
                elif alias.name in {_IMPORTLIB_UTIL, _IMPORTLIB_MACHINERY}:
                    if alias.asname is None:
                        loaders.importlib_names.add(_IMPORTLIB)
                elif alias.name == _IMPORTLIB_RESOURCES:
                    if alias.asname:
                        loaders.resources_names.add(alias.asname)
                    else:
                        loaders.importlib_names.add(_IMPORTLIB)
                elif alias.name == _PYDOC:
                    loaders.pydoc_names.add(alias.asname or alias.name)
                elif alias.name in {_PICKLE, _PICKLE_C}:
                    loaders.pickle_names.add(alias.asname or alias.name)
                elif alias.name == _LOGGING:
                    loaders.logging_names.add(alias.asname or alias.name)
                elif alias.name == _LOGGING_CONFIG:
                    if alias.asname:
                        loaders.logging_config_names.add(alias.asname)
                    else:
                        loaders.logging_names.add(_LOGGING)
        elif isinstance(node, ast.ImportFrom) and node.module == _PKGUTIL:
            for alias in node.names:
                bound = alias.asname or alias.name
                if alias.name == "*":
                    loaders.pkgutil_funcs.update(_PKGUTIL_NAME_FUNCS)
                    loaders.pkgutil_path_funcs.update(_PKGUTIL_PATH_FUNCS)
                elif alias.name in _PKGUTIL_NAME_FUNCS:
                    loaders.pkgutil_funcs.add(bound)
                elif alias.name in _PKGUTIL_PATH_FUNCS:
                    loaders.pkgutil_path_funcs.add(bound)
        elif isinstance(node, ast.ImportFrom) and node.module == _RUNPY:
            for alias in node.names:
                if alias.name == "*":
                    loaders.runpy_funcs.update({"run_module", "run_path"})
                else:
                    loaders.runpy_funcs.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module == _ZIPIMPORT:
            for alias in node.names:
                if alias.name == "*":
                    loaders.zipimport_funcs.add("zipimporter")
                else:
                    loaders.zipimport_funcs.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module in {_UNITTEST_MOCK, _MOCK}:
            for alias in node.names:
                if alias.name == "*":
                    loaders.mock_patch_names.add("patch")
                elif alias.name == "patch" or alias.name.startswith("patch"):
                    loaders.mock_patch_names.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module == _UNITTEST:
            for alias in node.names:
                if alias.name == "mock":
                    loaders.mock_module_names.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module == _IMPORTLIB:
            for alias in node.names:
                if alias.name == "resources":
                    loaders.resources_names.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module == _IMPORTLIB_RESOURCES:
            for alias in node.names:
                if alias.name == "*":
                    loaders.resources_funcs.update(_RESOURCES_FUNCS)
                elif alias.name in _RESOURCES_FUNCS:
                    loaders.resources_funcs.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module == _PYDOC:
            for alias in node.names:
                if alias.name == "*":
                    loaders.pydoc_funcs.update(_PYDOC_FUNCS)
                elif alias.name in _PYDOC_FUNCS:
                    loaders.pydoc_funcs.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module in {_PICKLE, _PICKLE_C}:
            for alias in node.names:
                if alias.name == "*":
                    loaders.pickle_funcs.update(_PICKLE_FUNCS)
                elif alias.name in _PICKLE_FUNCS:
                    loaders.pickle_funcs.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module == _LOGGING:
            for alias in node.names:
                if alias.name == "config":
                    loaders.logging_config_names.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module == _LOGGING_CONFIG:
            for alias in node.names:
                if alias.name == "*":
                    loaders.logging_config_funcs.update({"fileConfig", "listen"})
                    loaders.dict_config_names.add("dictConfig")
                elif alias.name == "dictConfig":
                    loaders.dict_config_names.add(alias.asname or alias.name)
                elif alias.name in {"fileConfig", "listen"}:
                    loaders.logging_config_funcs.add(alias.asname or alias.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assignments.append((target.id, node.value))
        elif (
            isinstance(node, ast.AnnAssign | ast.NamedExpr)
            and isinstance(node.target, ast.Name)
            and node.value is not None
        ):
            assignments.append((node.target.id, node.value))
    changed = True
    while changed:
        changed = False
        for name, value in assignments:
            bucket = _name_loader_alias_bucket(value, loaders)
            if bucket is not None and name not in bucket:
                bucket.add(name)
                changed = True
    return loaders


def _name_loader_alias_bucket(value: ast.expr, loaders: _NameLoaders) -> set[str] | None:
    if isinstance(value, ast.Name):
        if value.id in loaders.pkgutil_names:
            return loaders.pkgutil_names
        if value.id in loaders.runpy_names:
            return loaders.runpy_names
        if value.id in loaders.zipimport_names:
            return loaders.zipimport_names
        if value.id in loaders.mock_module_names:
            return loaders.mock_module_names
        if value.id in loaders.unittest_names:
            return loaders.unittest_names
        if value.id in loaders.pkgutil_funcs:
            return loaders.pkgutil_funcs
        if value.id in loaders.pkgutil_path_funcs:
            return loaders.pkgutil_path_funcs
        if value.id in loaders.runpy_funcs:
            return loaders.runpy_funcs
        if value.id in loaders.zipimport_funcs:
            return loaders.zipimport_funcs
        if value.id in loaders.mock_patch_names:
            return loaders.mock_patch_names
        if value.id in loaders.pydoc_names:
            return loaders.pydoc_names
        if value.id in loaders.pydoc_funcs:
            return loaders.pydoc_funcs
        if value.id in loaders.resources_names:
            return loaders.resources_names
        if value.id in loaders.resources_funcs:
            return loaders.resources_funcs
        if value.id in loaders.importlib_names:
            return loaders.importlib_names
        if value.id in loaders.pickle_names:
            return loaders.pickle_names
        if value.id in loaders.pickle_funcs:
            return loaders.pickle_funcs
        if value.id in loaders.logging_names:
            return loaders.logging_names
        if value.id in loaders.logging_config_names:
            return loaders.logging_config_names
        if value.id in loaders.logging_config_funcs:
            return loaders.logging_config_funcs
        if value.id in loaders.dict_config_names:
            return loaders.dict_config_names
        return None
    if _is_mock_module_expr(value, loaders):
        return loaders.mock_module_names
    if (
        isinstance(value, ast.Attribute)
        and value.attr == "patch"
        and _is_mock_module_expr(value.value, loaders)
    ):
        return loaders.mock_patch_names
    if isinstance(value, ast.Attribute) and isinstance(value.value, ast.Name):
        if value.value.id in loaders.pkgutil_names and value.attr in _PKGUTIL_NAME_FUNCS:
            return loaders.pkgutil_funcs
        if value.value.id in loaders.pkgutil_names and value.attr in _PKGUTIL_PATH_FUNCS:
            return loaders.pkgutil_path_funcs
        if value.value.id in loaders.runpy_names:
            return loaders.runpy_funcs
        if value.value.id in loaders.zipimport_names:
            return loaders.zipimport_funcs
        if value.value.id in loaders.pydoc_names and value.attr in _PYDOC_FUNCS:
            return loaders.pydoc_funcs
        if value.value.id in loaders.resources_names and value.attr in _RESOURCES_FUNCS:
            return loaders.resources_funcs
        if value.value.id in loaders.pickle_names and value.attr in _PICKLE_FUNCS:
            return loaders.pickle_funcs
        if value.value.id in loaders.logging_config_names and value.attr == "dictConfig":
            return loaders.dict_config_names
        if value.value.id in loaders.logging_config_names and value.attr in {
            "fileConfig",
            "listen",
        }:
            return loaders.logging_config_funcs
    if _is_resources_module_expr(value, loaders):
        return loaders.resources_names
    if (
        isinstance(value, ast.Attribute)
        and value.attr in _RESOURCES_FUNCS
        and _is_resources_module_expr(value.value, loaders)
    ):
        return loaders.resources_funcs
    if _is_logging_config_expr(value, loaders):
        return loaders.logging_config_names
    if (
        isinstance(value, ast.Attribute)
        and value.attr == "dictConfig"
        and _is_logging_config_expr(value.value, loaders)
    ):
        return loaders.dict_config_names
    if (
        isinstance(value, ast.Attribute)
        and value.attr in {"fileConfig", "listen"}
        and _is_logging_config_expr(value.value, loaders)
    ):
        return loaders.logging_config_funcs
    return None


def _is_resources_module_expr(node: ast.expr, loaders: _NameLoaders) -> bool:
    if isinstance(node, ast.Name) and node.id in loaders.resources_names:
        return True
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "resources"
        and isinstance(node.value, ast.Name)
        and node.value.id in loaders.importlib_names
    )


def _is_logging_config_expr(node: ast.expr, loaders: _NameLoaders) -> bool:
    if isinstance(node, ast.Name) and node.id in loaders.logging_config_names:
        return True
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "config"
        and isinstance(node.value, ast.Name)
        and node.value.id in loaders.logging_names
    )


def _is_mock_module_expr(node: ast.expr, loaders: _NameLoaders) -> bool:
    if isinstance(node, ast.Name) and node.id in loaders.mock_module_names:
        return True
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "mock"
        and isinstance(node.value, ast.Name)
        and node.value.id in loaders.unittest_names
    )


def _name_loader_call_kind(func: ast.expr, loaders: _NameLoaders) -> str | None:
    if isinstance(func, ast.Name):
        if func.id in loaders.pkgutil_path_funcs:
            return "pkgutil_path"
        if func.id in loaders.pkgutil_funcs:
            return "name"
        if func.id in loaders.runpy_funcs or func.id in loaders.zipimport_funcs:
            return "name"
        if func.id in loaders.mock_patch_names:
            return "name"
        if func.id in loaders.pydoc_funcs:
            return "name"
        if func.id in loaders.resources_funcs:
            return "resources"
        if func.id in loaders.pickle_funcs:
            return "unconditional"
        if func.id in loaders.dict_config_names:
            return "dict_config"
        if func.id in loaders.logging_config_funcs:
            return "unconditional"
        return None
    if not isinstance(func, ast.Attribute):
        return None
    if isinstance(func.value, ast.Name) and func.value.id in loaders.pkgutil_names:
        if func.attr in _PKGUTIL_PATH_FUNCS:
            return "pkgutil_path"
        if func.attr in _PKGUTIL_NAME_FUNCS:
            return "name"
    if isinstance(func.value, ast.Name) and func.value.id in loaders.runpy_names:
        return "name"
    if isinstance(func.value, ast.Name) and func.value.id in loaders.zipimport_names:
        return "name"
    if func.attr == "patch" and _is_mock_module_expr(func.value, loaders):
        return "name"
    if (
        func.attr in _MOCK_PATCH_ATTRS
        and isinstance(func.value, ast.Name)
        and func.value.id in loaders.mock_patch_names
    ):
        return "name"
    if (
        func.attr in _MOCK_PATCH_ATTRS
        and isinstance(func.value, ast.Attribute)
        and func.value.attr == "patch"
        and _is_mock_module_expr(func.value.value, loaders)
    ):
        return "name"
    if (
        isinstance(func.value, ast.Name)
        and func.value.id in loaders.pydoc_names
        and func.attr in _PYDOC_FUNCS
    ):
        return "name"
    if func.attr in _RESOURCES_FUNCS and _is_resources_module_expr(func.value, loaders):
        return "resources"
    if (
        isinstance(func.value, ast.Name)
        and func.value.id in loaders.pickle_names
        and func.attr in _PICKLE_FUNCS
    ):
        return "unconditional"
    if func.attr in _LOGGING_CONFIG_FUNCS and _is_logging_config_expr(func.value, loaders):
        return "dict_config" if func.attr == "dictConfig" else "unconditional"
    return None


def _name_loader_target_is_safe(
    node: ast.Call,
    kind: str,
    component_names: set[str],
    source_component: str | None = None,
) -> bool:
    if kind == "dict_config":
        return _dict_config_call_is_safe(node, component_names, source_component)
    target = _name_loader_target_arg(node, kind)
    if kind == "pkgutil_path" and target is None:
        return True
    if target is None:
        return False
    if isinstance(target, ast.Constant) and isinstance(target.value, str) and target.value:
        return _literal_loader_target_is_safe(
            target.value,
            component_names,
            source_component if kind == "resources" else None,
        )
    return False


def _name_loader_target_arg(node: ast.Call, kind: str) -> ast.expr | None:
    keywords = {keyword.arg: keyword.value for keyword in node.keywords if keyword.arg}
    if kind == "pkgutil_path":
        if node.args:
            return node.args[0]
        return keywords.get("path")
    if node.args:
        return node.args[0]
    for key in ("name", "fullname", "mod_name", "path_name", "target", "archive"):
        if key in keywords:
            return keywords[key]
    return None


def _literal_loader_target_is_safe(
    value: str,
    component_names: set[str],
    source_component: str | None = None,
) -> bool:
    dotted = normalize_module(_colon_name_to_dotted(value))
    first = dotted.split(".", maxsplit=1)[0]
    blocked_component = first in component_names or first == "components" or dotted == "components"
    if blocked_component and (source_component is None or first != source_component):
        return False
    path = value.replace("\\", "/")
    parts = [part for part in path.split("/") if part and part != "."]
    return "components" not in parts


def _source_component_name(path: Path, root: Path) -> str | None:
    try:
        relative = path.resolve().relative_to(root.resolve())
    except ValueError:
        return None
    parts = relative.parts
    if len(parts) >= 2 and parts[0] == "components":
        return parts[1]
    return None


def _dict_config_call_is_safe(
    node: ast.Call,
    component_names: set[str],
    source_component: str | None,
) -> bool:
    config: ast.expr | None = node.args[0] if node.args else None
    if config is None:
        for keyword in node.keywords:
            if keyword.arg == "config":
                config = keyword.value
                break
    if config is None:
        return False
    return _dict_config_value_is_safe(config, component_names, source_component)


def _dict_config_value_is_safe(
    node: ast.expr,
    component_names: set[str],
    source_component: str | None,
) -> bool:
    if isinstance(node, ast.Constant):
        if isinstance(node.value, str):
            return _dict_config_string_is_safe(node.value, component_names, source_component)
        return node.value is None or isinstance(node.value, (bool, int, float))
    if isinstance(node, ast.Dict):
        for key, value in zip(node.keys, node.values, strict=True):
            if key is None or not isinstance(key, ast.Constant) or not isinstance(key.value, str):
                return False
            if key.value in {"()", "class"} or key.value.endswith("()"):
                return False
            if not _dict_config_value_is_safe(value, component_names, source_component):
                return False
        return True
    if isinstance(node, (ast.List, ast.Tuple)):
        return all(
            _dict_config_value_is_safe(elt, component_names, source_component) for elt in node.elts
        )
    return False


def _dict_config_string_is_safe(
    value: str,
    component_names: set[str],
    source_component: str | None,
) -> bool:
    if "()" in value or "." in value or "://" in value:
        return False
    return not (value in component_names and value != source_component)


def _colon_name_to_dotted(value: str) -> str:
    if ":" not in value:
        return value
    module, attr = value.split(":", maxsplit=1)
    if not attr:
        return module
    return f"{module}.{attr}"


def _name_loader_handle_refs(
    tree: ast.AST,
    bindings: _Bindings,
    packages: _PkgTable,
    loaders: _NameLoaders,
) -> list[ImportRef]:
    parents = _parent_map(tree)
    refs: list[ImportRef] = []
    seen: set[int] = set()

    def _fail(node: ast.AST) -> None:
        marker = id(node)
        if marker in seen:
            return
        seen.add(marker)
        refs.append(_unresolved_ref(getattr(node, "lineno", 0)))

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _is_getattr_call(node, bindings) and node.args:
            target = node.args[0]
            if _is_name_loader_module_handle(
                target, loaders, packages
            ) or _is_name_loader_func_handle(target, loaders, packages):
                _fail(node)
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "vars"
            and node.args
            and (
                _is_name_loader_module_handle(node.args[0], loaders, packages)
                or _is_name_loader_func_handle(node.args[0], loaders, packages)
                or _is_importlib_module_handle(node.args[0], loaders, packages)
            )
        ):
            _fail(node)
        if (
            isinstance(node, ast.Attribute)
            and node.attr == "__call__"
            and (
                _is_name_loader_func_handle(node.value, loaders, packages)
                or _is_name_loader_module_handle(node.value, loaders, packages)
            )
        ):
            _fail(node)
        if (
            isinstance(node, ast.Attribute)
            and _is_name_loader_module_handle(node.value, loaders, packages)
            and not _allowed_loader_module_attr(node.value, node.attr, loaders)
        ):
            _fail(node)
            continue
        if (
            isinstance(node, ast.Attribute)
            and _is_importlib_module_handle(node.value, loaders, packages)
            and node.attr not in _loader_import_allowlist("importlib")
        ):
            _fail(node)
            continue
        if (
            isinstance(node, ast.Attribute)
            and _is_name_loader_func_handle(node.value, loaders, packages)
            and not _allowed_loader_func_attr(node.value, node.attr, loaders)
        ):
            _fail(node)
            continue
        if isinstance(node, ast.Attribute) and _is_patch_attr_handle(node, loaders):
            parent = parents.get(node)
            if not (isinstance(parent, ast.Call) and parent.func is node):
                _fail(node)
            continue
        if not isinstance(node, ast.expr):
            continue
        is_module = _is_name_loader_module_handle(node, loaders, packages)
        is_func = _is_name_loader_func_handle(node, loaders, packages)
        if not is_module and not is_func:
            continue
        if is_func and _name_loader_call_kind(node, loaders) == "unconditional":
            _fail(node)
            continue
        parent = parents.get(node)
        if _allowed_name_loader_handle_use(node, parent, is_func, loaders):
            continue
        _fail(node)
    return refs


def _allowed_name_loader_handle_use(
    node: ast.expr,
    parent: ast.AST | None,
    is_func: bool,
    loaders: _NameLoaders,
) -> bool:
    if parent is None or isinstance(parent, ast.Expr):
        return True
    if isinstance(parent, ast.Attribute) and parent.value is node:
        if is_func:
            return _allowed_loader_func_attr(node, parent.attr, loaders)
        if parent.attr in {"__call__", "__dict__"}:
            return False
        return _allowed_loader_module_attr(node, parent.attr, loaders)
    if isinstance(parent, ast.Call) and parent.func is node:
        return is_func
    if isinstance(parent, ast.Assign) and parent.value is node:
        return all(isinstance(target, ast.Name) for target in parent.targets)
    if isinstance(parent, ast.AnnAssign) and parent.value is node:
        return isinstance(parent.target, ast.Name)
    return isinstance(parent, ast.NamedExpr) and parent.value is node


def _allowed_loader_func_attr(
    node: ast.expr,
    attr: str,
    loaders: _NameLoaders,
) -> bool:
    if not _is_patch_func_handle(node, loaders):
        return False
    return attr in _MOCK_PATCH_HANDLE_ATTRS


def _is_patch_attr_handle(node: ast.expr, loaders: _NameLoaders) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr in _MOCK_PATCH_HANDLE_ATTRS
        and _is_patch_func_handle(node.value, loaders)
    )


def _dunder_globals_refs(tree: ast.AST, bindings: _Bindings) -> list[ImportRef]:
    tainted_names, tainted_attrs = _tainted_string_bindings(tree)
    refs: list[ImportRef] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "__globals__":
            refs.append(_unresolved_ref(node.lineno))
            continue
        if not isinstance(node, ast.Call) or not _is_getattr_call(node, bindings):
            continue
        attr_node = _getattr_attr_arg(node)
        if attr_node is None:
            continue
        if "__globals__" in _resolved_strings(attr_node, tainted_names, tainted_attrs):
            refs.append(_unresolved_ref(node.lineno))
    return refs


def _getattr_attr_arg(node: ast.Call) -> ast.expr | None:
    if len(node.args) >= 2:
        return node.args[1]
    for keyword in node.keywords:
        if keyword.arg in {"name", "attr"}:
            return keyword.value
    return None


def _resolved_strings(
    node: ast.expr,
    tainted_names: dict[str, set[str]],
    tainted_attrs: dict[str, set[str]],
) -> set[str]:
    flowing = _strings_flowing_into(node, tainted_names, tainted_attrs)
    if flowing:
        return flowing
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _resolved_strings(node.left, tainted_names, tainted_attrs)
        right = _resolved_strings(node.right, tainted_names, tainted_attrs)
        if left and right:
            return {f"{prefix}{suffix}" for prefix in left for suffix in right}
    return set()


def _is_patch_func_handle(node: ast.expr, loaders: _NameLoaders) -> bool:
    if isinstance(node, ast.Name):
        return node.id in loaders.mock_patch_names
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "patch"
        and _is_mock_module_expr(node.value, loaders)
    )


def _allowed_loader_module_attr(
    receiver: ast.expr,
    attr: str,
    loaders: _NameLoaders,
) -> bool:
    if attr in {"__dict__", "__call__"}:
        return False
    if isinstance(receiver, ast.Name):
        if receiver.id in loaders.pkgutil_names:
            return attr in (_PKGUTIL_NAME_FUNCS | _PKGUTIL_PATH_FUNCS)
        if receiver.id in loaders.runpy_names:
            return attr in {"run_module", "run_path"}
        if receiver.id in loaders.zipimport_names:
            return attr == "zipimporter"
        if receiver.id in loaders.pydoc_names:
            return attr in _PYDOC_FUNCS
        if receiver.id in loaders.resources_names:
            return attr in _RESOURCES_FUNCS
        if receiver.id in loaders.pickle_names:
            return False
        if receiver.id in loaders.logging_config_names:
            return attr == "dictConfig"
        if receiver.id in loaders.unittest_names:
            return attr in {"mock", "TestCase"}
        if receiver.id in loaders.mock_module_names:
            return attr == "patch"
    if _is_resources_module_expr(receiver, loaders):
        return attr in _RESOURCES_FUNCS
    if _is_logging_config_expr(receiver, loaders):
        return attr == "dictConfig"
    if _is_mock_module_expr(receiver, loaders):
        return attr == "patch"
    return False


def _is_importlib_module_handle(
    node: ast.expr,
    loaders: _NameLoaders,
    packages: _PkgTable,
) -> bool:
    if not isinstance(node, ast.Name):
        return False
    if not isinstance(node.ctx, ast.Load) or packages.is_param_name(node, node.id):
        return False
    return node.id in loaders.importlib_names


def _is_name_loader_module_handle(
    node: ast.expr,
    loaders: _NameLoaders,
    packages: _PkgTable,
) -> bool:
    if isinstance(node, ast.Name):
        if not isinstance(node.ctx, ast.Load) or packages.is_param_name(node, node.id):
            return False
        return node.id in (
            loaders.pkgutil_names
            | loaders.runpy_names
            | loaders.zipimport_names
            | loaders.mock_module_names
            | loaders.unittest_names
            | loaders.pydoc_names
            | loaders.resources_names
            | loaders.pickle_names
            | loaders.logging_config_names
        )
    if _is_resources_module_expr(node, loaders) or _is_logging_config_expr(node, loaders):
        return True
    if not _is_mock_module_expr(node, loaders):
        return False
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return not packages.is_param_name(node.value, node.value.id)
    return True


def _is_name_loader_func_handle(
    node: ast.expr,
    loaders: _NameLoaders,
    packages: _PkgTable,
) -> bool:
    if isinstance(node, ast.Name) and (
        not isinstance(node.ctx, ast.Load) or packages.is_param_name(node, node.id)
    ):
        return False
    if isinstance(node, ast.Attribute) and node.attr == "__call__":
        return False
    return _name_loader_call_kind(node, loaders) is not None


def _non_name_handle_assign_refs(
    tree: ast.AST,
    bindings: _Bindings,
    packages: _PkgTable,
    loaders: _NameLoaders | None = None,
) -> list[ImportRef]:
    if loaders is None:
        loaders = _collect_name_loaders(tree)
    refs: list[ImportRef] = []
    for node in ast.walk(tree):
        targets: list[ast.expr] = []
        values: list[ast.expr] = []
        lineno = getattr(node, "lineno", 0)
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
            values = [node.value]
        elif isinstance(node, ast.AnnAssign):
            if node.value is None:
                continue
            targets = [node.target]
            values = [node.value]
        elif isinstance(node, (ast.AugAssign, ast.NamedExpr)):
            targets = [node.target]
            values = [node.value]
        elif isinstance(node, ast.For | ast.AsyncFor):
            targets = [node.target]
            values = [node.iter]
        elif isinstance(node, ast.With | ast.AsyncWith):
            for item in node.items:
                if item.optional_vars is None:
                    if _is_handle_or_mapping_value(item.context_expr, bindings, packages, loaders):
                        refs.append(_unresolved_ref(lineno))
                    continue
                targets.append(item.optional_vars)
                values.append(item.context_expr)
        if not targets or not values:
            continue
        if not any(
            _value_contains_handle_or_mapping(value, bindings, packages, loaders)
            for value in values
        ):
            continue
        if all(_is_simple_name_target(target) for target in targets):
            continue
        refs.append(_unresolved_ref(lineno))
    return refs


def _unresolved_ref(lineno: int) -> ImportRef:
    return ImportRef(
        module="",
        names=(),
        lineno=lineno,
        dynamic=True,
        unresolved_dynamic=True,
    )


def _is_simple_name_target(node: ast.expr) -> bool:
    return isinstance(node, ast.Name)


def _value_contains_handle_or_mapping(
    node: ast.expr,
    bindings: _Bindings,
    packages: _PkgTable,
    loaders: _NameLoaders,
) -> bool:
    if _is_handle_or_mapping_value(node, bindings, packages, loaders):
        return True
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return any(
            _value_contains_handle_or_mapping(elt, bindings, packages, loaders) for elt in node.elts
        )
    return False


def _is_handle_or_mapping_value(
    node: ast.expr,
    bindings: _Bindings,
    packages: _PkgTable,
    loaders: _NameLoaders,
) -> bool:
    if _is_builtins_mapping_source(node, bindings):
        return True
    if _is_name_loader_module_handle(node, loaders, packages) or _is_name_loader_func_handle(
        node, loaders, packages
    ):
        return True
    if isinstance(node, ast.Name):
        return (
            node.id == "__builtins__"
            or node.id in bindings.importlib_names
            or node.id in bindings.builtins_names
            or node.id in bindings.util_names
            or node.id in bindings.machinery_names
            or node.id in bindings.loader_names
            or node.id in bindings.dynamic_names
            or node.id in packages.sys_names
            or node.id in packages.modules_names
        )
    if isinstance(node, ast.Attribute):
        if node.attr in {"sys", "importlib"}:
            return True
        if node.attr == "modules":
            return _is_sys_modules_attr(node, packages.sys_names) or (
                isinstance(node.value, ast.Name) and node.value.id in packages.modules_names
            )
        if node.attr == "util":
            return _is_util_expr(node, bindings)
        if node.attr == "machinery":
            return _is_machinery_expr(node, bindings)
        if node.attr == "__dict__":
            return (
                _is_builtins_expr(node.value, bindings)
                or _is_importlib_expr(node.value, bindings)
                or _is_loader_module_mapping_source(node.value, bindings)
            )
        return _is_sys_modules_attr(node, packages.sys_names)
    return False


_LOG_METHODS = frozenset(
    {"debug", "info", "warning", "warn", "error", "exception", "critical", "log"}
)
_LOGGER_NAMES = frozenset({"logger", "log", "logging"})


def iter_python_string_literals(path: Path) -> tuple[tuple[str, int], ...]:
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
    except (OSError, SyntaxError):
        return ()
    tainted_names, tainted_attrs = _tainted_string_bindings(tree)
    found: list[tuple[str, int]] = []
    seen: set[tuple[str, int]] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for index, arg in enumerate(node.args):
            if _is_sink_argument(node, index, None):
                continue
            for value in _strings_flowing_into(arg, tainted_names, tainted_attrs):
                item = (value, getattr(arg, "lineno", node.lineno))
                if item not in seen:
                    seen.add(item)
                    found.append(item)
        for keyword in node.keywords:
            if _is_sink_argument(node, None, keyword.arg):
                continue
            for value in _strings_flowing_into(keyword.value, tainted_names, tainted_attrs):
                item = (value, getattr(keyword.value, "lineno", node.lineno))
                if item not in seen:
                    seen.add(item)
                    found.append(item)
    return tuple(found)


def _tainted_string_bindings(tree: ast.AST) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    names: dict[str, set[str]] = {}
    attrs: dict[str, set[str]] = {}
    assignments: list[tuple[list[ast.expr], ast.expr]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            assignments.append((list(node.targets), node.value))
        elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
            assignments.append(([node.target], node.value))
    changed = True
    while changed:
        changed = False
        for targets, value in assignments:
            strings = _strings_flowing_into(value, names, attrs)
            if not strings:
                continue
            for target in targets:
                if _bind_tainted_strings(target, strings, names, attrs):
                    changed = True
    return names, attrs


def _bind_tainted_strings(
    target: ast.expr,
    strings: set[str],
    names: dict[str, set[str]],
    attrs: dict[str, set[str]],
) -> bool:
    changed = False
    if isinstance(target, ast.Name):
        bucket = names.setdefault(target.id, set())
        if not strings <= bucket:
            bucket.update(strings)
            changed = True
        return changed
    if isinstance(target, ast.Attribute):
        bucket = attrs.setdefault(target.attr, set())
        if not strings <= bucket:
            bucket.update(strings)
            changed = True
        return changed
    if isinstance(target, (ast.Tuple, ast.List)):
        for elt in target.elts:
            if _bind_tainted_strings(elt, strings, names, attrs):
                changed = True
    return changed


def _literal_strings_in(node: ast.expr) -> set[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        found: set[str] = set()
        for elt in node.elts:
            found.update(_literal_strings_in(elt))
        return found
    if isinstance(node, ast.Dict):
        found = set()
        for key in node.keys:
            if key is not None:
                found.update(_literal_strings_in(key))
        for value in node.values:
            found.update(_literal_strings_in(value))
        return found
    return set()


def _strings_flowing_into(
    node: ast.expr,
    tainted_names: dict[str, set[str]],
    tainted_attrs: dict[str, set[str]],
) -> set[str]:
    if isinstance(node, ast.Starred):
        return _strings_flowing_into(node.value, tainted_names, tainted_attrs)
    literal = _literal_strings_in(node)
    if literal:
        return literal
    if isinstance(node, ast.Name):
        return set(tainted_names.get(node.id, ()))
    if isinstance(node, ast.Attribute):
        return set(tainted_attrs.get(node.attr, ()))
    if isinstance(node, ast.Subscript):
        return _strings_flowing_into(node.value, tainted_names, tainted_attrs)
    return set()


def _is_sink_argument(call: ast.Call, index: int | None, keyword: str | None) -> bool:
    if _is_print_call(call) or _is_logging_call(call) or _is_warn_call(call):
        return True
    if not _is_exception_constructor(call):
        return False
    if keyword in {"message", "msg"}:
        return True
    return index == 0 and keyword is None


def _is_print_call(call: ast.Call) -> bool:
    func = call.func
    return isinstance(func, ast.Name) and func.id == "print"


def _is_warn_call(call: ast.Call) -> bool:
    func = call.func
    if isinstance(func, ast.Name) and func.id == "warn":
        return True
    return (
        isinstance(func, ast.Attribute)
        and func.attr == "warn"
        and isinstance(func.value, ast.Name)
        and func.value.id == "warnings"
    )


def _is_logging_call(call: ast.Call) -> bool:
    func = call.func
    if not isinstance(func, ast.Attribute) or func.attr not in _LOG_METHODS:
        return False
    return _is_logger_expr(func.value)


def _is_logger_expr(node: ast.expr) -> bool:
    if isinstance(node, ast.Name):
        return node.id in _LOGGER_NAMES or node.id.endswith("logger")
    if isinstance(node, ast.Attribute):
        if node.attr in _LOGGER_NAMES or node.attr.endswith("logger"):
            return True
        return _is_logger_expr(node.value)
    if isinstance(node, ast.Call):
        return _is_logger_expr(node.func)
    return False


def _is_exception_constructor(call: ast.Call) -> bool:
    func = call.func
    name = ""
    if isinstance(func, ast.Name):
        name = func.id
    elif isinstance(func, ast.Attribute):
        name = func.attr
    return name == "Exception" or name.endswith(("Error", "Exception"))


def iter_all_python_files(files: tuple[Path, ...]) -> tuple[Path, ...]:
    return tuple(path for path in files if path.suffix == ".py")
