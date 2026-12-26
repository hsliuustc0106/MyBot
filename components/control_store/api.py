"""Public control_store API: T1-T6, recovery, and lost-ack reconciliation."""

from __future__ import annotations

from control_store.store import (
    SCHEMA_VERSION,
    TERMINAL_STATUSES,
    AcceptSendResult,
    ApprovalRecord,
    ClearPhaseHook,
    CommitTerminalResult,
    ControlStore,
    ControlStoreBusy,
    ControlStoreConflict,
    ControlStoreError,
    ControlStoreNotFound,
    HarnessBinding,
    HistoryClearResult,
    MessageRecord,
    OperationRecord,
    RecoverResult,
    RequestStopResult,
    RunRecord,
    TerminalOutcome,
    apply_migrations_for_test,
)


def schema_version() -> int:
    return SCHEMA_VERSION


__all__ = [
    "TERMINAL_STATUSES",
    "SCHEMA_VERSION",
    "AcceptSendResult",
    "ApprovalRecord",
    "apply_migrations_for_test",
    "schema_version",
    "ClearPhaseHook",
    "CommitTerminalResult",
    "ControlStore",
    "ControlStoreBusy",
    "ControlStoreConflict",
    "ControlStoreError",
    "ControlStoreNotFound",
    "HarnessBinding",
    "HistoryClearResult",
    "MessageRecord",
    "OperationRecord",
    "RecoverResult",
    "RequestStopResult",
    "RunRecord",
    "TerminalOutcome",
]
