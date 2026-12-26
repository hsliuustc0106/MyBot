"""Install pinned DSH, apply the patch sequence, and verify post-patch SHA-256."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path
from typing import cast

from provider_dsh.paths import (
    CHECKSUM_PATH,
    DSH_BIN,
    DSH_PACKAGE_JSON,
    MIN_NODE_VERSION,
    PATCH_FILES,
    PATCHED_ACP_INDEX,
    PINNED_DSH_VERSION,
    RUNTIME_DIR,
)

_NODE_DIST = "https://nodejs.org/dist/v24.22.3/node-v24.22.3-linux-x64.tar.xz"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_checksums() -> dict[str, str]:
    payload = json.loads(CHECKSUM_PATH.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("checksums.json must be an object")
    typed_payload = cast(dict[str, object], payload)
    files = typed_payload.get("files")
    if not isinstance(files, dict) or not files:
        raise ValueError("checksums.json missing files")
    typed_files = cast(dict[object, object], files)
    result: dict[str, str] = {}
    for key, value in typed_files.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise ValueError("checksums.json files must map strings to strings")
        result[key] = value
    return result


def installed_dsh_version() -> str | None:
    if not DSH_PACKAGE_JSON.is_file():
        return None
    payload = json.loads(DSH_PACKAGE_JSON.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        return None
    typed_payload = cast(dict[str, object], payload)
    version = typed_payload.get("version")
    return version if isinstance(version, str) else None


def runtime_ready() -> bool:
    if installed_dsh_version() != PINNED_DSH_VERSION:
        return False
    if not PATCHED_ACP_INDEX.is_file() or not DSH_BIN.exists():
        return False
    try:
        expected = load_checksums()
    except (OSError, ValueError, json.JSONDecodeError):
        return False
    for relative, digest in expected.items():
        path = RUNTIME_DIR / relative
        if not path.is_file() or sha256_file(path) != digest:
            return False
    return True


def verify_runtime() -> None:
    version = installed_dsh_version()
    if version != PINNED_DSH_VERSION:
        raise RuntimeError("dsh version mismatch")
    if not PATCHED_ACP_INDEX.is_file():
        raise RuntimeError("dsh patch missing")
    expected = load_checksums()
    for relative, digest in expected.items():
        path = RUNTIME_DIR / relative
        if not path.is_file():
            raise RuntimeError("dsh patch missing")
        if sha256_file(path) != digest:
            raise RuntimeError("dsh patch checksum mismatch")
    text = PATCHED_ACP_INDEX.read_text(encoding="utf-8")
    if "prompt persistence flush failed" not in text or "SESSION_ALREADY_OWNED" not in text:
        raise RuntimeError("dsh patch missing")


def _parse_version(raw: str) -> tuple[int, int, int] | None:
    parts = raw.strip().lstrip("v").split(".")
    if len(parts) < 3:
        return None
    try:
        return int(parts[0]), int(parts[1]), int(parts[2])
    except ValueError:
        return None


def _node_version(node: str) -> tuple[int, int, int] | None:
    completed = subprocess.run(
        [node, "--version"],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        return None
    return _parse_version(completed.stdout)


def _download_node(cache_dir: Path) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    extracted = cache_dir / "node-v24.22.3-linux-x64" / "bin" / "node"
    if extracted.is_file():
        return extracted
    archive = cache_dir / "node-v24.22.3-linux-x64.tar.xz"
    if not archive.is_file():
        urllib.request.urlretrieve(_NODE_DIST, archive)
    with tarfile.open(archive, "r:xz") as tar:
        tar.extractall(cache_dir, filter="data")
    if not extracted.is_file():
        raise RuntimeError("downloaded Node archive is missing the node binary")
    return extracted


def resolve_node() -> Path:
    candidates: list[Path] = []
    env_node = os.environ.get("MYBOT_NODE")
    if env_node:
        candidates.append(Path(env_node))
    which = shutil.which("node")
    if which:
        candidates.append(Path(which))
    nvm_node = Path.home() / ".nvm" / "versions" / "node" / "v24.22.3" / "bin" / "node"
    candidates.append(nvm_node)
    for candidate in candidates:
        version = _node_version(str(candidate))
        if version is not None and version >= MIN_NODE_VERSION:
            return candidate
    return _download_node(RUNTIME_DIR / ".cache")


def _run(command: list[str], *, cwd: Path, env: dict[str, str]) -> None:
    completed = subprocess.run(command, cwd=cwd, env=env, check=False)
    if completed.returncode != 0:
        raise RuntimeError(f"command failed: {' '.join(command)}")


def apply_patches() -> None:
    for patch_file in PATCH_FILES:
        completed = subprocess.run(
            ["patch", "-p1", "--forward", "--batch", "-i", str(patch_file)],
            cwd=RUNTIME_DIR,
            check=False,
            capture_output=True,
            text=True,
        )
        if completed.returncode != 0:
            raise RuntimeError(f"failed to apply {patch_file.name}")


def write_checksums() -> dict[str, str]:
    relative = PATCHED_ACP_INDEX.relative_to(RUNTIME_DIR).as_posix()
    files = {relative: sha256_file(PATCHED_ACP_INDEX)}
    payload = {
        "dsh": PINNED_DSH_VERSION,
        "files": files,
    }
    CHECKSUM_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return files


def setup(*, write_manifest: bool = False) -> None:
    node = resolve_node()
    env = os.environ.copy()
    env["PATH"] = str(node.parent) + os.pathsep + env.get("PATH", "")
    npm = node.parent / "npm"
    npm_cmd = str(npm) if npm.is_file() else "npm"
    node_modules = RUNTIME_DIR / "node_modules"
    if node_modules.exists():
        shutil.rmtree(node_modules)
    _run([npm_cmd, "ci", "--ignore-scripts"], cwd=RUNTIME_DIR, env=env)
    apply_patches()
    if write_manifest or not CHECKSUM_PATH.is_file():
        write_checksums()
    verify_runtime()


def ensure_runtime() -> None:
    if runtime_ready():
        return
    setup(write_manifest=False)


def main(argv: list[str] | None = None) -> int:
    del argv
    try:
        setup(write_manifest=not CHECKSUM_PATH.is_file())
    except Exception as exc:
        print(f"setup_dsh failed: {exc}", file=sys.stderr)
        return 1
    print("setup_dsh: pinned DSH installed, patched, and checksums verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
