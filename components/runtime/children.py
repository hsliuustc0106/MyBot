"""Record spawned DSH children and reap verified leftovers on startup."""

from __future__ import annotations

import json
import os
import signal
import time
from pathlib import Path
from typing import cast

from runtime.procinfo import ProcessIdentity, identities_match, read_identity

REGISTRY_NAME = "children.json"
DEFAULT_GRACE_S = 2.0


def registry_path(data_dir: Path) -> Path:
    return data_dir / REGISTRY_NAME


def record_child(data_dir: Path, identity: ProcessIdentity, *, kind: str = "dsh") -> None:
    payload: dict[str, object] = {
        "children": [
            {
                "kind": kind,
                "pid": identity.pid,
                "start_time": identity.start_time,
                "cmdline": identity.cmdline,
            }
        ]
    }
    _write_registry(registry_path(data_dir), payload)


def clear_registry(data_dir: Path) -> None:
    path = registry_path(data_dir)
    if path.exists():
        path.unlink()


def load_recorded(data_dir: Path) -> tuple[ProcessIdentity, ...]:
    path = registry_path(data_dir)
    if not path.is_file():
        return ()
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ()
    if not isinstance(loaded, dict):
        return ()
    typed = cast(dict[str, object], loaded)
    raw_children = typed.get("children")
    if not isinstance(raw_children, list):
        return ()
    recorded: list[ProcessIdentity] = []
    items = cast(list[object], raw_children)
    for item in items:
        identity = _parse_identity(item)
        if identity is not None:
            recorded.append(identity)
    return tuple(recorded)


def reap_recorded_children(data_dir: Path, *, grace_s: float = DEFAULT_GRACE_S) -> tuple[int, ...]:
    reaped: list[int] = []
    for recorded in load_recorded(data_dir):
        if _reap_one(recorded, grace_s=grace_s):
            reaped.append(recorded.pid)
    clear_registry(data_dir)
    return tuple(reaped)


def identity_for_pid(pid: int) -> ProcessIdentity | None:
    return read_identity(pid)


def _reap_one(recorded: ProcessIdentity, *, grace_s: float) -> bool:
    live = read_identity(recorded.pid)
    if live is None:
        return False
    if not identities_match(recorded, live):
        return False
    _signal(recorded.pid, signal.SIGTERM)
    deadline = time.monotonic() + grace_s
    while time.monotonic() < deadline:
        current = read_identity(recorded.pid)
        if current is None or not identities_match(recorded, current):
            return True
        time.sleep(0.05)
    current = read_identity(recorded.pid)
    if current is None or not identities_match(recorded, current):
        return True
    _signal(recorded.pid, signal.SIGKILL)
    kill_deadline = time.monotonic() + grace_s
    while time.monotonic() < kill_deadline:
        current = read_identity(recorded.pid)
        if current is None or not identities_match(recorded, current):
            return True
        time.sleep(0.05)
    return True


def _signal(pid: int, sig: int) -> None:
    try:
        os.kill(pid, sig)
    except ProcessLookupError:
        return


def _parse_identity(item: object) -> ProcessIdentity | None:
    if not isinstance(item, dict):
        return None
    typed = cast(dict[str, object], item)
    pid = typed.get("pid")
    start_time = typed.get("start_time")
    cmdline = typed.get("cmdline")
    if not isinstance(pid, int) or pid <= 0:
        return None
    if not isinstance(start_time, str) or start_time == "":
        return None
    if not isinstance(cmdline, str) or cmdline == "":
        return None
    return ProcessIdentity(pid=pid, start_time=start_time, cmdline=cmdline)


def _write_registry(path: Path, payload: dict[str, object]) -> None:
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
