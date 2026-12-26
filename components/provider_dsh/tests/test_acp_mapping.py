"""ACP JSON-RPC error mapping stays on controlled HarnessError codes."""

from __future__ import annotations

from harness.api import HarnessNotFound, HarnessSessionOwned, HarnessUnavailable
from provider_dsh.acp import map_rpc_error


def test_session_already_owned_maps_to_controlled_error() -> None:
    error = map_rpc_error(
        {
            "code": -32603,
            "message": "Internal error: session already owned",
            "data": {"code": "SESSION_ALREADY_OWNED"},
        }
    )
    assert isinstance(error, HarnessSessionOwned)
    assert error.code == "SESSION_ALREADY_OWNED"
    assert "dsh" not in error.message.lower()


def test_unknown_rpc_error_does_not_leak_internal_text() -> None:
    error = map_rpc_error({"code": -32603, "message": "ECONNRESET stack trace"})
    assert isinstance(error, HarnessUnavailable)
    assert "ECONNRESET" not in error.message
    assert "stack" not in error.message


def test_owned_mapping_requires_data_code() -> None:
    error = map_rpc_error({"code": -32603, "message": "Internal error: session already owned"})
    assert isinstance(error, HarnessUnavailable)
    assert error.code == "UNAVAILABLE"


def test_missing_session_maps_to_not_found() -> None:
    error = map_rpc_error(
        {"code": -32602, "message": "Invalid params: session is not resumable: abc"}
    )
    assert isinstance(error, HarnessNotFound)
    assert error.code == "NOT_FOUND"
    assert "not resumable" not in error.message
    assert "abc" not in error.message
