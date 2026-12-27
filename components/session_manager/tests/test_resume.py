from __future__ import annotations

import pytest
from testing.fakes.harness_fake import FakeHarness

from control_store.api import ControlStore
from harness.api import HarnessNotFound, HarnessSessionOwned, HarnessUnavailable
from session_manager.api import SessionManager


class _OwnedHarness(FakeHarness):
    def resume_session(self, session_id: str, binding_id: str) -> None:
        del session_id, binding_id
        raise HarnessSessionOwned()


class _UnavailableHarness(FakeHarness):
    def resume_session(self, session_id: str, binding_id: str) -> None:
        del session_id, binding_id
        raise HarnessUnavailable("temporary harness fault")


class _MissingHarness(FakeHarness):
    def resume_session(self, session_id: str, binding_id: str) -> None:
        del session_id, binding_id
        raise HarnessNotFound()


def test_resume_owned_does_not_overwrite_binding(store: ControlStore) -> None:
    store.save_harness_binding("sess-1", "bind-keep", durable=True)
    manager = SessionManager(store, _OwnedHarness("reply"))
    try:
        with pytest.raises(HarnessSessionOwned) as raised:
            manager.start()
        assert raised.value.code == "SESSION_ALREADY_OWNED"
        binding = store.get_harness_binding("sess-1")
        assert binding is not None
        assert binding.binding_id == "bind-keep"
    finally:
        manager.close()


def test_resume_unavailable_does_not_overwrite_binding(store: ControlStore) -> None:
    store.save_harness_binding("sess-1", "bind-keep", durable=True)
    manager = SessionManager(store, _UnavailableHarness("reply"))
    try:
        with pytest.raises(HarnessUnavailable) as raised:
            manager.start()
        assert raised.value.code == "UNAVAILABLE"
        binding = store.get_harness_binding("sess-1")
        assert binding is not None
        assert binding.binding_id == "bind-keep"
    finally:
        manager.close()


def test_resume_not_found_opens_new_binding(store: ControlStore) -> None:
    store.save_harness_binding("sess-1", "bind-missing", durable=True)
    manager = SessionManager(store, _MissingHarness("reply"))
    try:
        manager.start()
        binding = store.get_harness_binding("sess-1")
        assert binding is not None
        assert binding.binding_id == "fake-sess-1"
    finally:
        manager.close()
