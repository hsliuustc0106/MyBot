"""Public session manager API."""

from __future__ import annotations

from session_manager.manager import (
    CANCEL_NOTICE,
    DEFAULT_SESSION_ID,
    INTERNAL_ERROR_MESSAGE,
    RECOVERY_NOTICE,
    EventListener,
    SessionEvent,
    SessionManager,
    StateSnapshot,
    client_error_message,
)

__all__ = [
    "CANCEL_NOTICE",
    "DEFAULT_SESSION_ID",
    "INTERNAL_ERROR_MESSAGE",
    "RECOVERY_NOTICE",
    "EventListener",
    "SessionEvent",
    "SessionManager",
    "StateSnapshot",
    "client_error_message",
]
