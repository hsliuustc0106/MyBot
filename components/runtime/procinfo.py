"""Cross-platform process identity used to reap recorded children safely."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ProcessIdentity:
    pid: int
    start_time: str
    cmdline: str


def read_identity(pid: int) -> ProcessIdentity | None:
    if pid <= 0:
        return None
    if not _pid_exists(pid):
        return None
    start_time = _start_time(pid)
    cmdline = _cmdline(pid)
    if start_time is None or cmdline is None:
        return None
    return ProcessIdentity(pid=pid, start_time=start_time, cmdline=cmdline)


def identities_match(recorded: ProcessIdentity, live: ProcessIdentity) -> bool:
    return (
        recorded.pid == live.pid
        and recorded.start_time == live.start_time
        and _normalize_cmdline(recorded.cmdline) == _normalize_cmdline(live.cmdline)
    )


def _pid_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    if sys.platform.startswith("linux"):
        try:
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        except OSError:
            return False
        close = stat.rfind(")")
        if close == -1:
            return True
        state = stat[close + 2 : close + 3]
        return state != "Z"
    return True


def _start_time(pid: int) -> str | None:
    if sys.platform.startswith("linux"):
        try:
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        except OSError:
            return None
        close = stat.rfind(")")
        if close == -1:
            return None
        fields = stat[close + 2 :].split()
        if len(fields) < 20:
            return None
        return fields[19]
    return _ps_field(pid, "lstart")


def _cmdline(pid: int) -> str | None:
    if sys.platform.startswith("linux"):
        try:
            raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            return None
        text = raw.replace(b"\x00", b" ").decode("utf-8", errors="replace").strip()
        return text or None
    return _ps_field(pid, "command")


def _ps_field(pid: int, field: str) -> str | None:
    try:
        completed = subprocess.run(
            ["ps", "-p", str(pid), "-o", f"{field}="],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError:
        return None
    if completed.returncode != 0:
        return None
    value = completed.stdout.strip()
    return value or None


def _normalize_cmdline(value: str) -> str:
    return " ".join(value.split())
