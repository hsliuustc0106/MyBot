from __future__ import annotations

import os
from pathlib import Path

from testing.fakes.llm_mock import LlmMock

from provider_dsh.api import DshHarness
from provider_dsh.setup_dsh import ensure_runtime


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
        environ_path = Path(f"/proc/{harness.pid}/environ")
        raw = environ_path.read_bytes()
        entries = [item.decode("utf-8", "replace") for item in raw.split(b"\x00") if item]
        keys = {item.split("=", maxsplit=1)[0] for item in entries}
        assert marker_name not in keys
        assert marker_value not in raw.decode("utf-8", "replace")
        assert "DEEPSEEK_API_KEY" in keys
        assert "DSH_HOME" in keys
    finally:
        harness.stop()
        if previous is None:
            os.environ.pop(marker_name, None)
        else:
            os.environ[marker_name] = previous
