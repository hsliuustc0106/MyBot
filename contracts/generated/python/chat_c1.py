"""Generated from contracts/schemas/chat-c1.v0.schema.json. Do not edit."""

from __future__ import annotations

from typing import Literal, NotRequired, TypedDict

PROTOCOL: Literal["CHAT-C1/v0"] = "CHAT-C1/v0"

ProtocolId = Literal["CHAT-C1/v0"]
NonEmptyString = str
SessionId = NonEmptyString
OperationId = NonEmptyString
RunId = NonEmptyString
MessageId = NonEmptyString
FeatureName = NonEmptyString
ErrorCode = Literal[
    "BUSY",
    "CONFLICT",
    "NOT_FOUND",
    "UNAVAILABLE",
    "UNAUTHORIZED",
    "INVALID",
    "INTERNAL",
]
SessionState = Literal["idle", "running"]
OperationStatus = Literal["accepted", "running", "completed", "cancelled", "failed", "unknown"]
RequestId = NonEmptyString
InvocationId = NonEmptyString
ApprovalDecision = Literal["approve", "deny"]
MessageSendMode = Literal["queue", "interrupt"]
QueueId = NonEmptyString
WriteId = NonEmptyString
Sha256Hex = str
SessionTitle = NonEmptyString
SessionListStatus = Literal["idle", "running", "pending_approval"]
SessionStatusKind = Literal["running", "pending_approval", "idle", "renamed", "deleted"]
ToolProgressStatus = Literal["started", "running", "completed", "failed"]


class ErrorObject(TypedDict):
    code: ErrorCode
    message: NonEmptyString


class UserMessage(TypedDict):
    id: MessageId
    role: Literal["user"]
    status: Literal["delivered"]
    text: str


class AssistantCompletedMessage(TypedDict):
    id: MessageId
    role: Literal["assistant"]
    status: Literal["completed"]
    text: str


class AssistantCancelledMessage(TypedDict):
    id: MessageId
    role: Literal["assistant"]
    status: Literal["cancelled"]


class AssistantUnknownMessage(TypedDict):
    id: MessageId
    role: Literal["assistant"]
    status: Literal["unknown"]


class AssistantFailedMessage(TypedDict):
    id: MessageId
    role: Literal["assistant"]
    status: Literal["failed"]
    error: ErrorObject


class ActiveRun(TypedDict):
    run_id: RunId
    operation_id: OperationId
    last_seq: int
    draft_text: str


class SessionOpenParams(TypedDict):
    protocol: ProtocolId
    token: NonEmptyString
    session_id: NotRequired[SessionId]
    features: NotRequired[list[FeatureName]]


class SessionOpenResult(TypedDict):
    protocol: ProtocolId
    session_id: SessionId
    features: list[FeatureName]


class MessageListParams(TypedDict):
    session_id: SessionId


class MessageListResult(TypedDict):
    session_id: SessionId
    messages: list[Message]


class MessageSendParams(TypedDict):
    session_id: SessionId
    operation_id: OperationId
    text: str
    mode: NotRequired[MessageSendMode]


class ReplyStopParams(TypedDict):
    session_id: SessionId
    operation_id: NotRequired[OperationId]
    run_id: NotRequired[RunId]


class ReplyStopCancelledResult(TypedDict):
    session_id: SessionId
    run_id: RunId
    status: Literal["cancelled"]


class ReplyStopIdleResult(TypedDict):
    session_id: SessionId
    run_id: RunId | None
    status: Literal["idle"]


class OperationGetParams(TypedDict):
    session_id: SessionId
    operation_id: OperationId


class OperationGetResult(TypedDict):
    session_id: SessionId
    operation_id: OperationId
    status: OperationStatus
    run_id: NotRequired[RunId]
    error: NotRequired[ErrorObject]


class StateSyncParams(TypedDict):
    session_id: SessionId


class StateSyncResult(TypedDict):
    session_id: SessionId
    state: SessionState
    active_run: ActiveRun | None
    last_message_id: MessageId | None


class HistoryClearParams(TypedDict):
    session_id: SessionId
    operation_id: NotRequired[OperationId]


class HistoryClearResult(TypedDict):
    session_id: SessionId


class RunStartedParams(TypedDict):
    session_id: SessionId
    run_id: RunId
    operation_id: OperationId


class MessageDeltaParams(TypedDict):
    session_id: SessionId
    run_id: RunId
    seq: int
    delta: str


class ReplyTerminalCompletedParams(TypedDict):
    session_id: SessionId
    run_id: RunId
    status: Literal["completed"]
    message: AssistantCompletedMessage


class ReplyTerminalCancelledParams(TypedDict):
    session_id: SessionId
    run_id: RunId
    status: Literal["cancelled"]
    message: AssistantCancelledMessage


class ReplyTerminalFailedParams(TypedDict):
    session_id: SessionId
    run_id: RunId
    status: Literal["failed"]
    message: AssistantFailedMessage


class ReplyTerminalUnknownParams(TypedDict):
    session_id: SessionId
    run_id: RunId
    status: Literal["unknown"]
    message: AssistantUnknownMessage


class StateChangedParams(TypedDict):
    session_id: SessionId
    state: SessionState


class SessionOpenRequest(TypedDict):
    id: RequestId
    method: Literal["session.open"]
    params: SessionOpenParams


class MessageListRequest(TypedDict):
    id: RequestId
    method: Literal["message.list"]
    params: MessageListParams


class MessageSendRequest(TypedDict):
    id: RequestId
    method: Literal["message.send"]
    params: MessageSendParams


class ReplyStopRequest(TypedDict):
    id: RequestId
    method: Literal["reply.stop"]
    params: ReplyStopParams


class OperationGetRequest(TypedDict):
    id: RequestId
    method: Literal["operation.get"]
    params: OperationGetParams


class StateSyncRequest(TypedDict):
    id: RequestId
    method: Literal["state.sync"]
    params: StateSyncParams


class HistoryClearRequest(TypedDict):
    id: RequestId
    method: Literal["history.clear"]
    params: HistoryClearParams


class SuccessResponse(TypedDict):
    id: RequestId
    result: dict[str, object]


class ErrorResponse(TypedDict):
    id: RequestId
    error: ErrorObject


class RunStartedEvent(TypedDict):
    event: Literal["run.started"]
    params: RunStartedParams


class MessageDeltaEvent(TypedDict):
    event: Literal["message.delta"]
    params: MessageDeltaParams


class ReplyTerminalEvent(TypedDict):
    event: Literal["reply.terminal"]
    params: ReplyTerminalParams


class StateChangedEvent(TypedDict):
    event: Literal["state.changed"]
    params: StateChangedParams


class ApprovalListParams(TypedDict):
    session_id: SessionId


class PendingApproval(TypedDict):
    session_id: SessionId
    invocation_id: InvocationId
    tool: NonEmptyString
    arguments: dict[str, object]


class ApprovalListResult(TypedDict):
    session_id: SessionId
    approvals: list[PendingApproval]


class ApprovalResolveParams(TypedDict):
    session_id: SessionId
    invocation_id: InvocationId
    decision: ApprovalDecision
    operation_id: OperationId


class ApprovalResolveResult(TypedDict):
    session_id: SessionId
    invocation_id: InvocationId
    decision: ApprovalDecision
    status: NonEmptyString
    result_text: str
    run_id: NotRequired[RunId]


class ApprovalRequestedParams(TypedDict):
    session_id: SessionId
    invocation_id: InvocationId
    tool: NonEmptyString
    arguments: dict[str, object]


class ApprovalListRequest(TypedDict):
    id: RequestId
    method: Literal["approval.list"]
    params: ApprovalListParams


class ApprovalResolveRequest(TypedDict):
    id: RequestId
    method: Literal["approval.resolve"]
    params: ApprovalResolveParams


class ApprovalRequestedEvent(TypedDict):
    event: Literal["approval.requested"]
    params: ApprovalRequestedParams


class MessageSendStartedResult(TypedDict):
    session_id: SessionId
    operation_id: OperationId
    user_message_id: MessageId
    run_id: RunId


class MessageSendQueuedResult(TypedDict):
    session_id: SessionId
    operation_id: OperationId
    queue_id: QueueId
    status: Literal["queued"]
    position: int


class SessionSummary(TypedDict):
    session_id: SessionId
    title: SessionTitle
    status: SessionListStatus


class SessionListParams(TypedDict):
    pass


class SessionListResult(TypedDict):
    sessions: list[SessionSummary]


class SessionCreateParams(TypedDict):
    operation_id: OperationId
    title: NotRequired[SessionTitle]


class SessionCreateResult(TypedDict):
    session_id: SessionId
    title: SessionTitle
    status: SessionListStatus


class SessionRenameParams(TypedDict):
    session_id: SessionId
    title: SessionTitle
    operation_id: OperationId


class SessionRenameResult(TypedDict):
    session_id: SessionId
    title: SessionTitle
    status: SessionListStatus


class SessionDeleteParams(TypedDict):
    session_id: SessionId
    operation_id: OperationId


class SessionDeleteResult(TypedDict):
    session_id: SessionId


class SessionStatusParams(TypedDict):
    session_id: SessionId
    status: SessionStatusKind
    title: NotRequired[SessionTitle]


class QueueItem(TypedDict):
    queue_id: QueueId
    operation_id: OperationId
    text: str
    position: int


class QueueListParams(TypedDict):
    session_id: SessionId


class QueueListResult(TypedDict):
    session_id: SessionId
    items: list[QueueItem]


class QueueEditParams(TypedDict):
    session_id: SessionId
    queue_id: QueueId
    operation_id: OperationId
    text: str


class QueueEditResult(TypedDict):
    session_id: SessionId
    item: QueueItem


class QueueCancelParams(TypedDict):
    session_id: SessionId
    queue_id: QueueId
    operation_id: OperationId


class QueueCancelResult(TypedDict):
    session_id: SessionId
    queue_id: QueueId


class QueueUpdatedParams(TypedDict):
    session_id: SessionId
    items: list[QueueItem]


class ToolProgressParams(TypedDict):
    session_id: SessionId
    run_id: RunId
    invocation_id: InvocationId
    tool: NonEmptyString
    status: ToolProgressStatus
    elapsed_ms: int
    arguments: dict[str, object]
    result_summary: str


class NoteWrittenParams(TypedDict):
    session_id: SessionId
    write_id: WriteId
    path: NonEmptyString
    summary: str
    sha256: Sha256Hex


class NoteUndoParams(TypedDict):
    session_id: SessionId
    write_id: WriteId
    operation_id: OperationId


class NoteUndoResult(TypedDict):
    session_id: SessionId
    write_id: WriteId
    status: Literal["undone"]


class SessionListRequest(TypedDict):
    id: RequestId
    method: Literal["session.list"]
    params: SessionListParams


class SessionCreateRequest(TypedDict):
    id: RequestId
    method: Literal["session.create"]
    params: SessionCreateParams


class SessionRenameRequest(TypedDict):
    id: RequestId
    method: Literal["session.rename"]
    params: SessionRenameParams


class SessionDeleteRequest(TypedDict):
    id: RequestId
    method: Literal["session.delete"]
    params: SessionDeleteParams


class QueueListRequest(TypedDict):
    id: RequestId
    method: Literal["queue.list"]
    params: QueueListParams


class QueueEditRequest(TypedDict):
    id: RequestId
    method: Literal["queue.edit"]
    params: QueueEditParams


class QueueCancelRequest(TypedDict):
    id: RequestId
    method: Literal["queue.cancel"]
    params: QueueCancelParams


class NoteUndoRequest(TypedDict):
    id: RequestId
    method: Literal["note.undo"]
    params: NoteUndoParams


class SessionStatusEvent(TypedDict):
    event: Literal["session.status"]
    params: SessionStatusParams


class QueueUpdatedEvent(TypedDict):
    event: Literal["queue.updated"]
    params: QueueUpdatedParams


class ToolProgressEvent(TypedDict):
    event: Literal["tool.progress"]
    params: ToolProgressParams


class NoteWrittenEvent(TypedDict):
    event: Literal["note.written"]
    params: NoteWrittenParams


Message = (
    UserMessage
    | AssistantCompletedMessage
    | AssistantCancelledMessage
    | AssistantFailedMessage
    | AssistantUnknownMessage
)
ReplyStopResult = ReplyStopCancelledResult | ReplyStopIdleResult
ReplyTerminalParams = (
    ReplyTerminalCompletedParams
    | ReplyTerminalCancelledParams
    | ReplyTerminalFailedParams
    | ReplyTerminalUnknownParams
)
Request = (
    SessionOpenRequest
    | MessageListRequest
    | MessageSendRequest
    | ReplyStopRequest
    | OperationGetRequest
    | StateSyncRequest
    | HistoryClearRequest
    | ApprovalListRequest
    | ApprovalResolveRequest
    | SessionListRequest
    | SessionCreateRequest
    | SessionRenameRequest
    | SessionDeleteRequest
    | QueueListRequest
    | QueueEditRequest
    | QueueCancelRequest
    | NoteUndoRequest
)
Event = (
    RunStartedEvent
    | MessageDeltaEvent
    | ReplyTerminalEvent
    | StateChangedEvent
    | ApprovalRequestedEvent
    | SessionStatusEvent
    | QueueUpdatedEvent
    | ToolProgressEvent
    | NoteWrittenEvent
)
MessageSendResult = MessageSendStartedResult | MessageSendQueuedResult

METHODS: tuple[str, ...] = (
    "session.open",
    "message.list",
    "message.send",
    "reply.stop",
    "operation.get",
    "state.sync",
    "history.clear",
    "approval.list",
    "approval.resolve",
    "session.list",
    "session.create",
    "session.rename",
    "session.delete",
    "queue.list",
    "queue.edit",
    "queue.cancel",
    "note.undo",
)
EVENTS: tuple[str, ...] = (
    "run.started",
    "message.delta",
    "reply.terminal",
    "state.changed",
    "approval.requested",
    "session.status",
    "queue.updated",
    "tool.progress",
    "note.written",
)
