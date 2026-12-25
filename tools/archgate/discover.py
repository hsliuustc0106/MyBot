"""Discover repository files and component manifests."""

from __future__ import annotations

import subprocess
import tomllib
from pathlib import Path

from tools.archgate.models import Component, RepoContext
from tools.archgate.paths import (
    FIXTURE_RELATIVE,
    fixture_tree,
    posix_relative,
    should_skip_dir,
)
from tools.archgate.schema import load_manifest, validate_manifest_data


def iter_repo_files(root: Path, *, skip_fixture_tree: bool) -> tuple[Path, ...]:
    tracked = _git_tracked_files(root, skip_fixture_tree=skip_fixture_tree)
    if tracked is not None:
        return tracked
    files: list[Path] = []
    for current, dirnames, filenames in _walk(root, skip_fixture_tree=skip_fixture_tree):
        current_path = Path(current)
        dirnames[:] = [
            name
            for name in dirnames
            if not should_skip_dir(
                root,
                current_path / name,
                skip_fixture_tree=skip_fixture_tree,
            )
        ]
        for filename in filenames:
            files.append(current_path / filename)
    files.sort()
    return tuple(files)


def _git_tracked_files(root: Path, *, skip_fixture_tree: bool) -> tuple[Path, ...] | None:
    if not (root / ".git").exists():
        return None
    completed = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "-c", "-o", "--exclude-standard"],
        check=False,
        capture_output=True,
    )
    if completed.returncode != 0:
        return None
    files: list[Path] = []
    fixture_prefix = FIXTURE_RELATIVE.as_posix() + "/"
    for raw in completed.stdout.split(b"\0"):
        if not raw:
            continue
        relative = raw.decode("utf-8")
        if skip_fixture_tree and (
            relative == FIXTURE_RELATIVE.as_posix() or relative.startswith(fixture_prefix)
        ):
            continue
        files.append(root / relative)
    files.sort()
    return tuple(files)


def _walk(root: Path, *, skip_fixture_tree: bool) -> list[tuple[str, list[str], list[str]]]:
    walked: list[tuple[str, list[str], list[str]]] = []
    for current, dirnames, filenames in root.walk():
        current_path = Path(current)
        if current_path != root and should_skip_dir(
            root,
            current_path,
            skip_fixture_tree=skip_fixture_tree,
        ):
            dirnames[:] = []
            continue
        walked.append((str(current_path), dirnames, filenames))
    return walked


def discover_components(root: Path) -> tuple[Component, ...]:
    components_dir = root / "components"
    if not components_dir.is_dir():
        return ()

    components: list[Component] = []
    for child in sorted(components_dir.iterdir(), key=lambda path: path.name):
        if child.name.startswith("."):
            continue
        if not child.is_dir():
            component = Component(
                directory=child,
                manifest_path=child / "component.toml",
                load_errors=[f"{posix_relative(root, child)} 不是组件目录"],
            )
            components.append(component)
            continue
        components.append(_load_component(root, child))
    return tuple(components)


def _load_component(root: Path, directory: Path) -> Component:
    manifest_path = directory / "component.toml"
    component = Component(directory=directory, manifest_path=manifest_path)
    relative = posix_relative(root, manifest_path)
    if not manifest_path.is_file():
        component.load_errors.append(f"缺少 {relative}")
        return component
    try:
        raw = load_manifest(manifest_path)
    except tomllib.TOMLDecodeError as exc:
        component.load_errors.append(f"{relative} 不是合法 TOML: {exc}")
        return component
    except OSError as exc:
        component.load_errors.append(f"无法读取 {relative}: {exc}")
        return component

    component.raw = raw
    manifest, errors = validate_manifest_data(raw)
    component.manifest = manifest
    component.load_errors.extend(f"{relative}: {error}" for error in errors)
    if manifest is not None and manifest.name != directory.name:
        component.load_errors.append(
            f"{relative}: name {manifest.name!r} 必须与目录名 {directory.name!r} 一致"
        )
    return component


_AG06_NEGATIVE_FIXTURES = frozenset(
    {
        "ag06_negative",
        "ag06_negative_case",
        "ag06_negative_dsh",
        "ag06_negative_oversize",
    }
)


def iter_fixture_files(root: Path) -> tuple[Path, ...]:
    fixture_root = fixture_tree(root)
    if not fixture_root.is_dir():
        return ()
    files: list[Path] = []
    for current, dirnames, filenames in fixture_root.walk():
        current_path = Path(current)
        dirnames[:] = [name for name in dirnames if name not in {"__pycache__", ".git"}]
        if current_path == fixture_root:
            dirnames[:] = [name for name in dirnames if name not in _AG06_NEGATIVE_FIXTURES]
        elif current_path.parent == fixture_root and current_path.name in _AG06_NEGATIVE_FIXTURES:
            dirnames[:] = []
            continue
        for filename in filenames:
            files.append(current_path / filename)
    files.sort()
    return tuple(files)


def build_context(root: Path) -> RepoContext:
    resolved = root.resolve()
    skip_fixture_tree = fixture_tree(resolved).is_dir()
    return RepoContext(
        root=resolved,
        files=iter_repo_files(resolved, skip_fixture_tree=skip_fixture_tree),
        components=discover_components(resolved),
        skip_fixture_tree=skip_fixture_tree,
    )
