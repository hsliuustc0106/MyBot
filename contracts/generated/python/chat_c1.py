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
ErrorCode = Literal["BUSY", "CONFLICT", "NOT_FOUND", "UNAVAILABLE", "UNAUTHORIZED", "INVALID"]
SessionState = Literal["idle", "running"]
OperationStatus = Literal["accepted", "running", "completed", "cancelled", "failed", "unknown"]
RequestId = NonEmptyString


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


class MessageSendResult(TypedDict):
    session_id: SessionId
    operation_id: OperationId
    user_message_id: MessageId
    run_id: RunId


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
)
Event = RunStartedEvent | MessageDeltaEvent | ReplyTerminalEvent | StateChangedEvent

METHODS: tuple[str, ...] = (
    "session.open",
    "message.list",
    "message.send",
    "reply.stop",
    "operation.get",
    "state.sync",
    "history.clear",
)
EVENTS: tuple[str, ...] = (
    "run.started",
    "message.delta",
    "reply.terminal",
    "state.changed",
)
