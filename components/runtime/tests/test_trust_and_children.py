from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import cast

from testing.s7.support import write_static_ui

from runtime.children import load_recorded, record_child, unregister_child
from runtime.launch import LaunchOptions, resolve_data_dir, start_local
from runtime.procinfo import ProcessIdentity
from runtime.trust import UntrustedPath, require_trusted_dir, require_trusted_file


def test_symlink_data_dir_is_rejected(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    linked = tmp_path / "linked"
    linked.symlink_to(real)
    try:
        require_trusted_dir(linked)
    except UntrustedPath:
        pass
    else:
        raise AssertionError("expected symlink directory to be rejected")
    try:
        resolve_data_dir(linked)
    except UntrustedPath:
        return
    raise AssertionError("expected symlink data_dir to be rejected")


def test_symlink_children_json_is_rejected(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere.json"
    target.write_text("{}", encoding="utf-8")
    linked = tmp_path / "children.json"
    linked.symlink_to(target)
    try:
        require_trusted_file(linked)
    except UntrustedPath:
        pass
    else:
        raise AssertionError("expected symlink children.json to be rejected")
    identity = ProcessIdentity(pid=1, start_time="1", cmdline="stub")
    try:
        record_child(tmp_path, identity)
    except UntrustedPath:
        return
    raise AssertionError("expected record_child to reject symlink registry")


def test_record_child_keeps_other_keys(tmp_path: Path) -> None:
    first = ProcessIdentity(pid=11, start_time="a", cmdline="one")
    second = ProcessIdentity(pid=22, start_time="b", cmdline="two")
    record_child(tmp_path, first, kind="dsh", key="dsh")
    record_child(tmp_path, second, kind="stub", key="stub")
    loaded = load_recorded(tmp_path)
    pids = {item.pid for item in loaded}
    assert pids == {11, 22}
    payload = json.loads((tmp_path / "children.json").read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    typed_payload = cast(dict[str, object], payload)
    children = typed_payload["children"]
    assert isinstance(children, dict)
    typed_children = cast(dict[str, object], children)
    assert set(typed_children) == {"dsh", "stub"}
    unregister_child(tmp_path, "dsh")
    remaining = load_recorded(tmp_path)
    assert [item.pid for item in remaining] == [22]


def test_start_local_rejects_symlink_data_dir(tmp_path: Path) -> None:
    real = tmp_path / "real-data"
    real.mkdir()
    linked = tmp_path / "linked-data"
    linked.symlink_to(real)
    os.environ["MYBOT_WEB_UI_DIR"] = str(write_static_ui(tmp_path / "ui"))

    async def body() -> None:
        try:
            await start_local(
                LaunchOptions(
                    data_dir=linked,
                    open_browser=False,
                    harness="fake",
                )
            )
        except UntrustedPath:
            return
        raise AssertionError("expected start_local to reject symlink data_dir")

    try:
        asyncio.run(body())
    finally:
        os.environ.pop("MYBOT_WEB_UI_DIR", None)
