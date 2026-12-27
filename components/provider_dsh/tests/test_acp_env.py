from __future__ import annotations

from pathlib import Path

from provider_dsh.acp import (
    ALLOWED_ENV_KEYS,
    STDERR_RING_BYTES,
    build_child_env,
    clip_stderr_ring,
    redact_secrets,
)


def test_child_env_drops_non_allowlisted_host_secret(tmp_path: Path) -> None:
    marker = "p2-" + "host-secret-" + "value"
    source = {
        "PATH": "/usr/bin",
        "HOME": "/home/tester",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "MYBOT_TEST_SECRET": marker,
        "AWS_SECRET_ACCESS_KEY": marker,
    }
    env = build_child_env(
        dsh_home=tmp_path / "dsh-home",
        llm_base_url="http://127.0.0.1:9",
        api_key="dummy-dsh-key",
        node=tmp_path / "node",
        source=source,
    )
    assert "MYBOT_TEST_SECRET" not in env
    assert "AWS_SECRET_ACCESS_KEY" not in env
    assert marker not in env.values()
    assert set(env) <= set(ALLOWED_ENV_KEYS)
    assert env["DSH_HOME"] == str(tmp_path / "dsh-home")
    assert env["HOME"] == str(tmp_path / "dsh-home")
    assert env["DEEPSEEK_API_KEY"] == "dummy-dsh-key"
    assert env["LANG"] == "C.UTF-8"
    assert env["LC_ALL"] == "C.UTF-8"


def test_child_env_drops_keenable_api_key(tmp_path: Path) -> None:
    secret = "keen" + "_child_" + "fixture" + "value"
    source = {
        "PATH": "/usr/bin",
        "HOME": "/home/tester",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "KEENABLE_API_KEY": secret,
    }
    env = build_child_env(
        dsh_home=tmp_path / "dsh-home",
        llm_base_url="http://127.0.0.1:9",
        api_key="dummy-dsh-key",
        node=tmp_path / "node",
        source=source,
    )
    assert "KEENABLE_API_KEY" not in env
    assert secret not in env.values()


def test_stderr_ring_is_bounded_and_redacts_api_key() -> None:
    secret = "sk-" + "live-" + "not-a-real-key"
    noisy = ("head-" + secret + "-tail\n") * 400
    redacted = redact_secrets(noisy, (secret,))
    clipped = clip_stderr_ring(redacted)
    assert secret not in clipped
    assert "[redacted]" in clipped
    assert len(clipped.encode("utf-8")) <= STDERR_RING_BYTES
