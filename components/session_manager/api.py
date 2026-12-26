"""Public session manager API."""

from __future__ import annotations

from session_manager.manager import (
    DEFAULT_SESSION_ID,
    EventListener,
    SessionEvent,
    SessionManager,
    StateSnapshot,
)

__all__ = [
    "DEFAULT_SESSION_ID",
    "EventListener",
    "SessionEvent",
    "SessionManager",
    "StateSnapshot",
]
