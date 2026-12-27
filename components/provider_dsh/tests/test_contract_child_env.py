from __future__ import annotations

import os
import subprocess
from pathlib import Path

from testing.fakes.llm_mock import LlmMock

from provider_dsh.api import DshHarness
from provider_dsh.setup_dsh import ensure_runtime


def _child_environ_blob(pid: int) -> str:
    proc_path = Path(f"/proc/{pid}/environ")
    if proc_path.is_file():
        return proc_path.read_bytes().decode("utf-8", "replace")
    completed = subprocess.run(
        ["ps", "eww", "-p", str(pid)],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout


def test_non_allowlisted_host_env_does_not_reach_dsh(
    tmp_path: Path,
    llm_mock: LlmMock,
) -> None:
    ensure_runtime()
    marker_name = "MYBOT_TEST_SECRET"
    marker_value = "p2-" + "child-env-" + "marker"
    previous = os.environ.get(marker_name)
    os.environ[marker_name] = marker_value
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    harness = DshHarness(
        dsh_home=tmp_path / "dsh-home",
        workspace=workspace,
        llm_base_url=llm_mock.base_url,
    )
    try:
        harness.start()
        blob = _child_environ_blob(harness.pid)
        assert marker_name not in blob
        assert marker_value not in blob
        assert "DEEPSEEK_API_KEY=" in blob or "DEEPSEEK_API_KEY" in blob
        assert "DSH_HOME=" in blob or "DSH_HOME" in blob
    finally:
        harness.stop()
        if previous is None:
            os.environ.pop(marker_name, None)
        else:
            os.environ[marker_name] = previous
