"""Single-writer ownership, SIGSTOP freeze, and SESSION_ALREADY_OWNED."""

from __future__ import annotations

import os
import signal
import time

import pytest
from testing.fakes.llm_mock import LlmMock

from harness.api import HarnessSessionOwned
from provider_dsh.api import DshHarness


def _second(harness: DshHarness, llm_mock: LlmMock) -> DshHarness:
    other = DshHarness(
        dsh_home=harness.dsh_home,
        workspace=harness.workspace,
        llm_base_url=llm_mock.base_url,
    )
    other.start()
    return other


def test_second_writer_rejected_until_close(harness: DshHarness, llm_mock: LlmMock) -> None:
    binding = harness.open_session("sess-own")
    other = _second(harness, llm_mock)
    try:
        with pytest.raises(HarnessSessionOwned) as raised:
            other.resume_session("sess-own", binding)
        assert raised.value.code == "SESSION_ALREADY_OWNED"
        harness.close_session("sess-own")
        other.resume_session("sess-own", binding)
    finally:
        other.stop()


def test_sigstop_writer_does_not_expire(harness: DshHarness, llm_mock: LlmMock) -> None:
    binding = harness.open_session("sess-stop")
    harness.freeze()
    other = _second(harness, llm_mock)
    try:
        with pytest.raises(HarnessSessionOwned):
            other.resume_session("sess-stop", binding)
        pid = harness.pid
        os.kill(pid, signal.SIGKILL)
        deadline = time.time() + 5
        while time.time() < deadline:
            try:
                os.kill(pid, 0)
            except OSError:
                break
            time.sleep(0.05)
        harness.kill()
        other.resume_session("sess-stop", binding)
    finally:
        other.stop()


def test_owned_error_exposes_session_already_owned_code(
    harness: DshHarness, llm_mock: LlmMock
) -> None:
    binding = harness.open_session("sess-code")
    other = _second(harness, llm_mock)
    try:
        with pytest.raises(HarnessSessionOwned) as raised:
            other.resume_session("sess-code", binding)
        assert raised.value.code == "SESSION_ALREADY_OWNED"
    finally:
        other.stop()
