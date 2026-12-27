export const PROTOCOL = "CHAT-C1/v0" as const;

export type ProtocolId = "CHAT-C1/v0";

export type NonEmptyString = string;

export type SessionId = NonEmptyString;

export type OperationId = NonEmptyString;

export type RunId = NonEmptyString;

export type MessageId = NonEmptyString;

export type FeatureName = NonEmptyString;

export type ErrorCode = "BUSY" | "CONFLICT" | "NOT_FOUND" | "UNAVAILABLE" | "UNAUTHORIZED" | "INVALID" | "INTERNAL";

export interface ErrorObject {
  code: ErrorCode;
  message: NonEmptyString;
}

export interface UserMessage {
  id: MessageId;
  role: "user";
  status: "delivered";
  text: string;
}

export interface AssistantCompletedMessage {
  id: MessageId;
  role: "assistant";
  status: "completed";
  text: string;
}

export interface AssistantCancelledMessage {
  id: MessageId;
  role: "assistant";
  status: "cancelled";
}

export interface AssistantUnknownMessage {
  id: MessageId;
  role: "assistant";
  status: "unknown";
}

export interface AssistantFailedMessage {
  id: MessageId;
  role: "assistant";
  status: "failed";
  error: ErrorObject;
}

export type Message = UserMessage | AssistantCompletedMessage | AssistantCancelledMessage | AssistantFailedMessage | AssistantUnknownMessage;

export type SessionState = "idle" | "running";

export type OperationStatus = "accepted" | "running" | "completed" | "cancelled" | "failed" | "unknown";

export interface ActiveRun {
  run_id: RunId;
  operation_id: OperationId;
  last_seq: number;
  draft_text: string;
}

export interface SessionOpenParams {
  protocol: ProtocolId;
  token: NonEmptyString;
  session_id?: SessionId;
  features?: Array<FeatureName>;
}

export interface SessionOpenResult {
  protocol: ProtocolId;
  session_id: SessionId;
  features: Array<FeatureName>;
}

export interface MessageListParams {
  session_id: SessionId;
}

export interface MessageListResult {
  session_id: SessionId;
  messages: Array<Message>;
}

export interface MessageSendParams {
  session_id: SessionId;
  operation_id: OperationId;
  text: string;
  mode?: MessageSendMode;
}

export interface ReplyStopParams {
  session_id: SessionId;
  operation_id?: OperationId;
  run_id?: RunId;
}

export interface ReplyStopCancelledResult {
  session_id: SessionId;
  run_id: RunId;
  status: "cancelled";
}

export interface ReplyStopIdleResult {
  session_id: SessionId;
  run_id: RunId | null;
  status: "idle";
}

export type ReplyStopResult = ReplyStopCancelledResult | ReplyStopIdleResult;

export interface OperationGetParams {
  session_id: SessionId;
  operation_id: OperationId;
}

export interface OperationGetResult {
  session_id: SessionId;
  operation_id: OperationId;
  status: OperationStatus;
  run_id?: RunId;
  error?: ErrorObject;
}

export interface StateSyncParams {
  session_id: SessionId;
}

export interface StateSyncResult {
  session_id: SessionId;
  state: SessionState;
  active_run: ActiveRun | null;
  last_message_id: MessageId | null;
}

export interface HistoryClearParams {
  session_id: SessionId;
  operation_id?: OperationId;
}

export interface HistoryClearResult {
  session_id: SessionId;
}

export interface RunStartedParams {
  session_id: SessionId;
  run_id: RunId;
  operation_id: OperationId;
}

export interface MessageDeltaParams {
  session_id: SessionId;
  run_id: RunId;
  seq: number;
  delta: string;
}

export interface ReplyTerminalCompletedParams {
  session_id: SessionId;
  run_id: RunId;
  status: "completed";
  message: AssistantCompletedMessage;
}

export interface ReplyTerminalCancelledParams {
  session_id: SessionId;
  run_id: RunId;
  status: "cancelled";
  message: AssistantCancelledMessage;
}

export interface ReplyTerminalFailedParams {
  session_id: SessionId;
  run_id: RunId;
  status: "failed";
  message: AssistantFailedMessage;
}

export interface ReplyTerminalUnknownParams {
  session_id: SessionId;
  run_id: RunId;
  status: "unknown";
  message: AssistantUnknownMessage;
}

export type ReplyTerminalParams = ReplyTerminalCompletedParams | ReplyTerminalCancelledParams | ReplyTerminalFailedParams | ReplyTerminalUnknownParams;

export interface StateChangedParams {
  session_id: SessionId;
  state: SessionState;
}

export type RequestId = NonEmptyString;

export interface SessionOpenRequest {
  id: RequestId;
  method: "session.open";
  params: SessionOpenParams;
}

export interface MessageListRequest {
  id: RequestId;
  method: "message.list";
  params: MessageListParams;
}

export interface MessageSendRequest {
  id: RequestId;
  method: "message.send";
  params: MessageSendParams;
}

export interface ReplyStopRequest {
  id: RequestId;
  method: "reply.stop";
  params: ReplyStopParams;
}

export interface OperationGetRequest {
  id: RequestId;
  method: "operation.get";
  params: OperationGetParams;
}

export interface StateSyncRequest {
  id: RequestId;
  method: "state.sync";
  params: StateSyncParams;
}

export interface HistoryClearRequest {
  id: RequestId;
  method: "history.clear";
  params: HistoryClearParams;
}

export type Request = SessionOpenRequest | MessageListRequest | MessageSendRequest | ReplyStopRequest | OperationGetRequest | StateSyncRequest | HistoryClearRequest | ApprovalListRequest | ApprovalResolveRequest | SessionListRequest | SessionCreateRequest | SessionRenameRequest | SessionDeleteRequest | QueueListRequest | QueueEditRequest | QueueCancelRequest | NoteUndoRequest;

export interface SuccessResponse {
  id: RequestId;
  result: Record<string, unknown>;
}

export interface ErrorResponse {
  id: RequestId;
  error: ErrorObject;
}

export interface RunStartedEvent {
  event: "run.started";
  params: RunStartedParams;
}

export interface MessageDeltaEvent {
  event: "message.delta";
  params: MessageDeltaParams;
}

export interface ReplyTerminalEvent {
  event: "reply.terminal";
  params: ReplyTerminalParams;
}

export interface StateChangedEvent {
  event: "state.changed";
  params: StateChangedParams;
}

export type Event = RunStartedEvent | MessageDeltaEvent | ReplyTerminalEvent | StateChangedEvent | ApprovalRequestedEvent | SessionStatusEvent | QueueUpdatedEvent | ToolProgressEvent | NoteWrittenEvent;

export type InvocationId = NonEmptyString;

export type ApprovalDecision = "approve" | "deny";

export interface ApprovalListParams {
  session_id: SessionId;
}

export interface PendingApproval {
  session_id: SessionId;
  invocation_id: InvocationId;
  tool: NonEmptyString;
  arguments: Record<string, unknown>;
}

export interface ApprovalListResult {
  session_id: SessionId;
  approvals: Array<PendingApproval>;
}

export interface ApprovalResolveParams {
  session_id: SessionId;
  invocation_id: InvocationId;
  decision: ApprovalDecision;
  operation_id: OperationId;
}

export interface ApprovalResolveResult {
  session_id: SessionId;
  invocation_id: InvocationId;
  decision: ApprovalDecision;
  status: NonEmptyString;
  result_text: string;
  run_id?: RunId;
}

export interface ApprovalRequestedParams {
  session_id: SessionId;
  invocation_id: InvocationId;
  tool: NonEmptyString;
  arguments: Record<string, unknown>;
}

export interface ApprovalListRequest {
  id: RequestId;
  method: "approval.list";
  params: ApprovalListParams;
}

export interface ApprovalResolveRequest {
  id: RequestId;
  method: "approval.resolve";
  params: ApprovalResolveParams;
}

export interface ApprovalRequestedEvent {
  event: "approval.requested";
  params: ApprovalRequestedParams;
}

export interface MessageSendStartedResult {
  session_id: SessionId;
  operation_id: OperationId;
  user_message_id: MessageId;
  run_id: RunId;
}

export interface MessageSendQueuedResult {
  session_id: SessionId;
  operation_id: OperationId;
  queue_id: QueueId;
  status: "queued";
  position: number;
}

export type MessageSendResult = MessageSendStartedResult | MessageSendQueuedResult;

export type MessageSendMode = "queue" | "interrupt";

export type QueueId = NonEmptyString;

export type WriteId = NonEmptyString;

export type Sha256Hex = string;

export type SessionTitle = NonEmptyString;

export type SessionListStatus = "idle" | "running" | "pending_approval";

export type SessionStatusKind = "running" | "pending_approval" | "idle" | "renamed" | "deleted";

export type ToolProgressStatus = "started" | "running" | "completed" | "failed";

export interface SessionSummary {
  session_id: SessionId;
  title: SessionTitle;
  status: SessionListStatus;
}

export interface SessionListParams {
}

export interface SessionListResult {
  sessions: Array<SessionSummary>;
}

export interface SessionCreateParams {
  operation_id: OperationId;
  title?: SessionTitle;
}

export interface SessionCreateResult {
  session_id: SessionId;
  title: SessionTitle;
  status: SessionListStatus;
}

export interface SessionRenameParams {
  session_id: SessionId;
  title: SessionTitle;
  operation_id: OperationId;
}

export interface SessionRenameResult {
  session_id: SessionId;
  title: SessionTitle;
  status: SessionListStatus;
}

export interface SessionDeleteParams {
  session_id: SessionId;
  operation_id: OperationId;
}

export interface SessionDeleteResult {
  session_id: SessionId;
}

export interface SessionStatusParams {
  session_id: SessionId;
  status: SessionStatusKind;
  title?: SessionTitle;
}

export interface QueueItem {
  queue_id: QueueId;
  operation_id: OperationId;
  text: string;
  position: number;
}

export interface QueueListParams {
  session_id: SessionId;
}

export interface QueueListResult {
  session_id: SessionId;
  items: Array<QueueItem>;
}

export interface QueueEditParams {
  session_id: SessionId;
  queue_id: QueueId;
  operation_id: OperationId;
  text: string;
}

export interface QueueEditResult {
  session_id: SessionId;
  item: QueueItem;
}

export interface QueueCancelParams {
  session_id: SessionId;
  queue_id: QueueId;
  operation_id: OperationId;
}

export interface QueueCancelResult {
  session_id: SessionId;
  queue_id: QueueId;
}

export interface QueueUpdatedParams {
  session_id: SessionId;
  items: Array<QueueItem>;
}

export interface ToolProgressParams {
  session_id: SessionId;
  run_id: RunId;
  invocation_id: InvocationId;
  tool: NonEmptyString;
  status: ToolProgressStatus;
  elapsed_ms: number;
  arguments: Record<string, unknown>;
  result_summary: string;
}

export interface NoteWrittenParams {
  session_id: SessionId;
  write_id: WriteId;
  path: NonEmptyString;
  summary: string;
  sha256: Sha256Hex;
}

export interface NoteUndoParams {
  session_id: SessionId;
  write_id: WriteId;
  operation_id: OperationId;
}

export interface NoteUndoResult {
  session_id: SessionId;
  write_id: WriteId;
  status: "undone";
}

export interface SessionListRequest {
  id: RequestId;
  method: "session.list";
  params: SessionListParams;
}

export interface SessionCreateRequest {
  id: RequestId;
  method: "session.create";
  params: SessionCreateParams;
}

export interface SessionRenameRequest {
  id: RequestId;
  method: "session.rename";
  params: SessionRenameParams;
}

export interface SessionDeleteRequest {
  id: RequestId;
  method: "session.delete";
  params: SessionDeleteParams;
}

export interface QueueListRequest {
  id: RequestId;
  method: "queue.list";
  params: QueueListParams;
}

export interface QueueEditRequest {
  id: RequestId;
  method: "queue.edit";
  params: QueueEditParams;
}

export interface QueueCancelRequest {
  id: RequestId;
  method: "queue.cancel";
  params: QueueCancelParams;
}

export interface NoteUndoRequest {
  id: RequestId;
  method: "note.undo";
  params: NoteUndoParams;
}

export interface SessionStatusEvent {
  event: "session.status";
  params: SessionStatusParams;
}

export interface QueueUpdatedEvent {
  event: "queue.updated";
  params: QueueUpdatedParams;
}

export interface ToolProgressEvent {
  event: "tool.progress";
  params: ToolProgressParams;
}

export interface NoteWrittenEvent {
  event: "note.written";
  params: NoteWrittenParams;
}

export type MethodName = "session.open" | "message.list" | "message.send" | "reply.stop" | "operation.get" | "state.sync" | "history.clear" | "approval.list" | "approval.resolve" | "session.list" | "session.create" | "session.rename" | "session.delete" | "queue.list" | "queue.edit" | "queue.cancel" | "note.undo";
export type EventName = "run.started" | "message.delta" | "reply.terminal" | "state.changed" | "approval.requested" | "session.status" | "queue.updated" | "tool.progress" | "note.written";
