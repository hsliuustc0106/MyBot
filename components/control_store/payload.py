from __future__ import annotations

MAX_PAYLOAD_BYTES = 32768
TRUNCATION_NOTICE = "\n[truncated]"
EVENT_RETENTION_DAYS = 7


def payload_nbytes(text: str) -> int:
    return len(text.encode("utf-8"))


def payload_exceeds_limit(text: str, *, limit: int = MAX_PAYLOAD_BYTES) -> bool:
    return payload_nbytes(text) > limit


def truncate_payload(text: str, *, limit: int = MAX_PAYLOAD_BYTES) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= limit:
        return text
    notice = TRUNCATION_NOTICE.encode("utf-8")
    budget = max(0, limit - len(notice))
    clipped = encoded[:budget]
    while clipped:
        try:
            return clipped.decode("utf-8") + TRUNCATION_NOTICE
        except UnicodeDecodeError:
            clipped = clipped[:-1]
    return TRUNCATION_NOTICE.lstrip("\n")
