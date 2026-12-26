"""Structured errors raised by the CHAT-C1 headless client."""

from __future__ import annotations


class ChatC1Error(Exception):
    """Base error for the headless client."""


class ProtocolError(ChatC1Error):
    """The peer sent a frame that is not a CHAT-C1 response or event."""


class RpcError(ChatC1Error):
    """The server returned a CHAT-C1 error object."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class SeqGapError(ChatC1Error):
    """message.delta seq skipped one or more values."""

    def __init__(self, run_id: str, expected: int, actual: int) -> None:
        super().__init__(f"seq gap on {run_id}: expected {expected}, got {actual}")
        self.run_id = run_id
        self.expected = expected
        self.actual = actual


class RequestTimeoutError(ChatC1Error):
    """A request or terminal wait exceeded its deadline."""


class DisconnectedError(ChatC1Error):
    """The WebSocket closed while a request or event wait was pending."""
