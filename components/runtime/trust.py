from __future__ import annotations

import os
import stat
from pathlib import Path


class UntrustedPath(RuntimeError):
    pass


def require_trusted_dir(path: Path) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError as exc:
        raise UntrustedPath(f"路径不存在: {path}") from exc
    if stat.S_ISLNK(info.st_mode):
        raise UntrustedPath(f"拒绝符号链接目录: {path}")
    if not stat.S_ISDIR(info.st_mode):
        raise UntrustedPath(f"路径不是目录: {path}")
    if info.st_uid != os.getuid():
        raise UntrustedPath(f"目录属主不是当前用户: {path}")


def require_trusted_file(path: Path) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode):
        raise UntrustedPath(f"拒绝符号链接文件: {path}")
    if not stat.S_ISREG(info.st_mode):
        raise UntrustedPath(f"路径不是普通文件: {path}")
    if info.st_uid != os.getuid():
        raise UntrustedPath(f"文件属主不是当前用户: {path}")
