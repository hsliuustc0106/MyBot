"""Shared data structures for archgate."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Violation:
    rule_id: str
    path: str
    message: str

    def format(self) -> str:
        return f"{self.rule_id} {self.path}: {self.message}"


@dataclass(frozen=True)
class ComponentManifest:
    name: str
    kind: str
    language: str
    owner: str
    summary: str
    public_interfaces: tuple[str, ...]
    sole_writer: tuple[str, ...]
    allowed_dependencies: tuple[str, ...]
    test_roots: tuple[str, ...]


@dataclass
class Component:
    directory: Path
    manifest_path: Path
    raw: dict[str, object] | None = None
    manifest: ComponentManifest | None = None
    load_errors: list[str] = field(default_factory=lambda: list[str]())

    @property
    def dir_name(self) -> str:
        return self.directory.name


@dataclass
class RepoContext:
    root: Path
    files: tuple[Path, ...]
    components: tuple[Component, ...]
    skip_fixture_tree: bool
