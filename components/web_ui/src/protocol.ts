import {
  PROTOCOL,
  type Event,
  type Message,
  type MessageListResult,
  type MessageSendMode,
  type MessageSendResult,
  type ReplyStopResult,
  type SessionOpenResult,
  type StateSyncResult,
} from "../../../contracts/generated/ts/chat_c1";

export const UI_FEATURES = [
  "session.multi",
  "host.approval",
  "turn.queue",
  "tool.progress",
  "note.undo",
] as const;

export class RpcFailure extends Error {
  readonly code: string;

  constructor(code: string, message: string) {
    super(message);
    this.code = code;
  }
}

type Pending = {
  resolve: (value: Record<string, unknown>) => void;
  reject: (error: Error) => void;
};

export interface SessionSummaryView {
  session_id: string;
  title: string;
  status: "idle" | "running" | "pending_approval";
}

export interface ApprovalView {
  session_id: string;
  invocation_id: string;
  tool: string;
  arguments: Record<string, unknown>;
}

export interface QueueItemView {
  queue_id: string;
  operation_id: string;
  text: string;
  position: number;
}

export class ChatClient {
  private socket: WebSocket | null = null;
  private nextId = 1;
  private readonly pending = new Map<string, Pending>();
  sessionId: string | null = null;
  features: string[] = [];

  constructor(
    private readonly wsUrl: string,
    private readonly token: string,
    private readonly onEvent: (event: Event) => void,
    private readonly onClose: () => void,
  ) {}

  get connected(): boolean {
    return this.socket !== null && this.socket.readyState === WebSocket.OPEN;
  }

  hasFeature(name: string): boolean {
    return this.features.includes(name);
  }

  connect(): Promise<void> {
    this.close();
    return new Promise((resolve, reject) => {
      const socket = new WebSocket(this.wsUrl);
      this.socket = socket;
      socket.addEventListener("open", () => resolve());
      socket.addEventListener("error", () => reject(new Error("websocket error")));
      socket.addEventListener("close", () => {
        this.failPending(new Error("websocket closed"));
        this.onClose();
      });
      socket.addEventListener("message", (message) => {
        this.handleFrame(message.data);
      });
    });
  }

  close(): void {
    const socket = this.socket;
    this.socket = null;
    if (socket !== null) {
      socket.close();
    }
    this.failPending(new Error("websocket closed"));
  }

  async openSession(sessionId?: string): Promise<SessionOpenResult> {
    const params: Record<string, unknown> = {
      protocol: PROTOCOL,
      token: this.token,
      features: [...UI_FEATURES],
    };
    if (sessionId !== undefined) {
      params.session_id = sessionId;
    }
    const result = await this.request("session.open", params);
    const opened = asSessionOpen(result);
    this.sessionId = opened.session_id;
    this.features = opened.features;
    return opened;
  }

  async listSessions(): Promise<SessionSummaryView[]> {
    const result = await this.request("session.list", {});
    if (!Array.isArray(result.sessions)) {
      throw new Error("invalid session.list result");
    }
    return result.sessions.map(asSessionSummary);
  }

  async createSession(operationId: string, title?: string): Promise<SessionSummaryView> {
    const params: Record<string, unknown> = { operation_id: operationId };
    if (title !== undefined) {
      params.title = title;
    }
    return asSessionSummary(await this.request("session.create", params));
  }

  async renameSession(sessionId: string, title: string, operationId: string): Promise<SessionSummaryView> {
    return asSessionSummary(
      await this.request("session.rename", {
        session_id: sessionId,
        title,
        operation_id: operationId,
      }),
    );
  }

  async deleteSession(sessionId: string, operationId: string): Promise<void> {
    await this.request("session.delete", { session_id: sessionId, operation_id: operationId });
  }

  async listMessages(sessionId?: string): Promise<Message[]> {
    const result = await this.request("message.list", { session_id: this.requireSession(sessionId) });
    const listed = asMessageList(result);
    this.sessionId = listed.session_id;
    return listed.messages;
  }

  async sendMessage(
    operationId: string,
    text: string,
    mode?: MessageSendMode,
    sessionId?: string,
  ): Promise<MessageSendResult> {
    const params: Record<string, unknown> = {
      session_id: this.requireSession(sessionId),
      operation_id: operationId,
      text,
    };
    if (mode !== undefined) {
      params.mode = mode;
    }
    return asSendResult(await this.request("message.send", params));
  }

  async stopReply(runId: string | null, sessionId?: string): Promise<ReplyStopResult> {
    const params: Record<string, unknown> = { session_id: this.requireSession(sessionId) };
    if (runId !== null) {
      params.run_id = runId;
    }
    return asStop(await this.request("reply.stop", params));
  }

  async syncState(sessionId?: string): Promise<StateSyncResult> {
    return asStateSync(await this.request("state.sync", { session_id: this.requireSession(sessionId) }));
  }

  async clearHistory(sessionId?: string): Promise<void> {
    await this.request("history.clear", { session_id: this.requireSession(sessionId) });
  }

  async listApprovals(sessionId?: string): Promise<ApprovalView[]> {
    const result = await this.request("approval.list", { session_id: this.requireSession(sessionId) });
    if (!Array.isArray(result.approvals)) {
      throw new Error("invalid approval.list result");
    }
    return result.approvals.map(asApproval);
  }

  async resolveApproval(
    invocationId: string,
    decision: "approve" | "deny",
    operationId: string,
    sessionId?: string,
  ): Promise<void> {
    await this.request("approval.resolve", {
      session_id: this.requireSession(sessionId),
      invocation_id: invocationId,
      decision,
      operation_id: operationId,
    });
  }

  async listQueue(sessionId?: string): Promise<QueueItemView[]> {
    const result = await this.request("queue.list", { session_id: this.requireSession(sessionId) });
    return asQueueItems(result.items);
  }

  async editQueue(queueId: string, text: string, operationId: string, sessionId?: string): Promise<void> {
    await this.request("queue.edit", {
      session_id: this.requireSession(sessionId),
      queue_id: queueId,
      operation_id: operationId,
      text,
    });
  }

  async cancelQueue(queueId: string, operationId: string, sessionId?: string): Promise<void> {
    await this.request("queue.cancel", {
      session_id: this.requireSession(sessionId),
      queue_id: queueId,
      operation_id: operationId,
    });
  }

  async undoNote(writeId: string, operationId: string, sessionId?: string): Promise<void> {
    await this.request("note.undo", {
      session_id: this.requireSession(sessionId),
      write_id: writeId,
      operation_id: operationId,
    });
  }

  focus(sessionId: string): void {
    this.sessionId = sessionId;
  }

  private requireSession(sessionId?: string): string {
    if (sessionId !== undefined && sessionId !== "") {
      return sessionId;
    }
    if (this.sessionId === null) {
      throw new Error("session is not open");
    }
    return this.sessionId;
  }

  private request(method: string, params: Record<string, unknown>): Promise<Record<string, unknown>> {
    const socket = this.socket;
    if (socket === null || socket.readyState !== WebSocket.OPEN) {
      return Promise.reject(new Error("websocket is not open"));
    }
    const id = `ui-${this.nextId}`;
    this.nextId += 1;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      socket.send(JSON.stringify({ id, method, params }));
    });
  }

  private handleFrame(raw: unknown): void {
    if (typeof raw !== "string") {
      return;
    }
    let loaded: unknown;
    try {
      loaded = JSON.parse(raw);
    } catch {
      return;
    }
    if (!isRecord(loaded)) {
      return;
    }
    const id = loaded.id;
    if (typeof id === "string" && this.pending.has(id)) {
      const pending = this.pending.get(id);
      this.pending.delete(id);
      if (pending === undefined) {
        return;
      }
      const error = loaded.error;
      if (isRecord(error) && typeof error.code === "string" && typeof error.message === "string") {
        pending.reject(new RpcFailure(error.code, error.message));
        return;
      }
      if (isRecord(loaded.result)) {
        pending.resolve(loaded.result);
        return;
      }
      pending.reject(new Error("invalid response"));
      return;
    }
    const event = asEvent(loaded);
    if (event !== null) {
      this.onEvent(event);
    }
  }

  private failPending(error: Error): void {
    for (const pending of this.pending.values()) {
      pending.reject(error);
    }
    this.pending.clear();
  }
}

function asSessionOpen(result: Record<string, unknown>): SessionOpenResult {
  if (result.protocol !== PROTOCOL || typeof result.session_id !== "string") {
    throw new Error("invalid session.open result");
  }
  const features = Array.isArray(result.features)
    ? result.features.filter((item): item is string => typeof item === "string")
    : [];
  return { protocol: PROTOCOL, session_id: result.session_id, features };
}

function asSessionSummary(value: unknown): SessionSummaryView {
  if (!isRecord(value) || typeof value.session_id !== "string" || typeof value.title !== "string") {
    throw new Error("invalid session summary");
  }
  if (value.status !== "idle" && value.status !== "running" && value.status !== "pending_approval") {
    throw new Error("invalid session status");
  }
  return { session_id: value.session_id, title: value.title, status: value.status };
}

function asApproval(value: unknown): ApprovalView {
  if (
    !isRecord(value) ||
    typeof value.session_id !== "string" ||
    typeof value.invocation_id !== "string" ||
    typeof value.tool !== "string" ||
    !isRecord(value.arguments)
  ) {
    throw new Error("invalid approval");
  }
  return {
    session_id: value.session_id,
    invocation_id: value.invocation_id,
    tool: value.tool,
    arguments: value.arguments,
  };
}

function asQueueItems(value: unknown): QueueItemView[] {
  if (!Array.isArray(value)) {
    throw new Error("invalid queue items");
  }
  return value.map((item) => {
    if (
      !isRecord(item) ||
      typeof item.queue_id !== "string" ||
      typeof item.operation_id !== "string" ||
      typeof item.text !== "string" ||
      typeof item.position !== "number"
    ) {
      throw new Error("invalid queue item");
    }
    return {
      queue_id: item.queue_id,
      operation_id: item.operation_id,
      text: item.text,
      position: item.position,
    };
  });
}

function asSendResult(result: Record<string, unknown>): MessageSendResult {
  if (typeof result.session_id !== "string" || typeof result.operation_id !== "string") {
    throw new Error("invalid message.send result");
  }
  if (result.status === "queued") {
    if (typeof result.queue_id !== "string" || typeof result.position !== "number") {
      throw new Error("invalid queued send result");
    }
    return {
      session_id: result.session_id,
      operation_id: result.operation_id,
      queue_id: result.queue_id,
      status: "queued",
      position: result.position,
    };
  }
  if (typeof result.user_message_id !== "string" || typeof result.run_id !== "string") {
    throw new Error("invalid started send result");
  }
  return {
    session_id: result.session_id,
    operation_id: result.operation_id,
    user_message_id: result.user_message_id,
    run_id: result.run_id,
  };
}

function asMessageList(result: Record<string, unknown>): MessageListResult {
  if (typeof result.session_id !== "string" || !Array.isArray(result.messages)) {
    throw new Error("invalid message.list result");
  }
  return {
    session_id: result.session_id,
    messages: result.messages.map(asMessage),
  };
}

function asMessage(value: unknown): Message {
  if (!isRecord(value) || typeof value.id !== "string" || typeof value.role !== "string") {
    throw new Error("invalid message");
  }
  if (value.role === "user") {
    if (value.status !== "delivered" || typeof value.text !== "string") {
      throw new Error("invalid user message");
    }
    return { id: value.id, role: "user", status: "delivered", text: value.text };
  }
  if (value.role !== "assistant" || typeof value.status !== "string") {
    throw new Error("invalid assistant message");
  }
  if (value.status === "completed") {
    if (typeof value.text !== "string") {
      throw new Error("completed assistant missing text");
    }
    return { id: value.id, role: "assistant", status: "completed", text: value.text };
  }
  if (value.status === "cancelled") {
    return { id: value.id, role: "assistant", status: "cancelled" };
  }
  if (value.status === "unknown") {
    return { id: value.id, role: "assistant", status: "unknown" };
  }
  if (value.status === "failed") {
    const error = value.error;
    if (!isRecord(error) || typeof error.code !== "string" || typeof error.message !== "string") {
      throw new Error("failed assistant missing error");
    }
    return {
      id: value.id,
      role: "assistant",
      status: "failed",
      error: { code: error.code as MessageFailedCode, message: error.message },
    };
  }
  throw new Error("unknown assistant status");
}

type MessageFailedCode =
  | "BUSY"
  | "CONFLICT"
  | "NOT_FOUND"
  | "UNAVAILABLE"
  | "UNAUTHORIZED"
  | "INVALID"
  | "INTERNAL";

function asStop(result: Record<string, unknown>): ReplyStopResult {
  if (typeof result.session_id !== "string") {
    throw new Error("invalid reply.stop result");
  }
  if (result.status === "cancelled" && typeof result.run_id === "string") {
    return { session_id: result.session_id, run_id: result.run_id, status: "cancelled" };
  }
  if (result.status === "idle") {
    const runId = result.run_id === null || typeof result.run_id === "string" ? result.run_id : null;
    return { session_id: result.session_id, run_id: runId, status: "idle" };
  }
  throw new Error("invalid reply.stop status");
}

function asStateSync(result: Record<string, unknown>): StateSyncResult {
  if (typeof result.session_id !== "string" || (result.state !== "idle" && result.state !== "running")) {
    throw new Error("invalid state.sync result");
  }
  const last = result.last_message_id;
  const lastMessageId = last === null || typeof last === "string" ? last : null;
  return {
    session_id: result.session_id,
    state: result.state,
    active_run: asActiveRun(result.active_run),
    last_message_id: lastMessageId,
  };
}

function asActiveRun(value: unknown): StateSyncResult["active_run"] {
  if (value === null) {
    return null;
  }
  if (!isRecord(value)) {
    throw new Error("invalid active_run");
  }
  if (
    typeof value.run_id !== "string" ||
    typeof value.operation_id !== "string" ||
    typeof value.last_seq !== "number" ||
    typeof value.draft_text !== "string"
  ) {
    throw new Error("invalid active_run fields");
  }
  return {
    run_id: value.run_id,
    operation_id: value.operation_id,
    last_seq: value.last_seq,
    draft_text: value.draft_text,
  };
}

function asEvent(value: Record<string, unknown>): Event | null {
  if (typeof value.event !== "string" || !isRecord(value.params)) {
    return null;
  }
  const params = value.params;
  if (typeof params.session_id !== "string") {
    return null;
  }
  if (value.event === "run.started") {
    if (typeof params.run_id !== "string" || typeof params.operation_id !== "string") {
      return null;
    }
    return {
      event: "run.started",
      params: {
        session_id: params.session_id,
        run_id: params.run_id,
        operation_id: params.operation_id,
      },
    };
  }
  if (value.event === "message.delta") {
    if (
      typeof params.run_id !== "string" ||
      typeof params.seq !== "number" ||
      typeof params.delta !== "string"
    ) {
      return null;
    }
    return {
      event: "message.delta",
      params: {
        session_id: params.session_id,
        run_id: params.run_id,
        seq: params.seq,
        delta: params.delta,
      },
    };
  }
  if (value.event === "reply.terminal") {
    const message = asMessage(params.message);
    if (message.role !== "assistant") {
      return null;
    }
    if (params.status === "completed" && message.status === "completed" && typeof params.run_id === "string") {
      return {
        event: "reply.terminal",
        params: { session_id: params.session_id, run_id: params.run_id, status: "completed", message },
      };
    }
    if (params.status === "cancelled" && message.status === "cancelled" && typeof params.run_id === "string") {
      return {
        event: "reply.terminal",
        params: { session_id: params.session_id, run_id: params.run_id, status: "cancelled", message },
      };
    }
    if (params.status === "failed" && message.status === "failed" && typeof params.run_id === "string") {
      return {
        event: "reply.terminal",
        params: { session_id: params.session_id, run_id: params.run_id, status: "failed", message },
      };
    }
    if (params.status === "unknown" && message.status === "unknown" && typeof params.run_id === "string") {
      return {
        event: "reply.terminal",
        params: { session_id: params.session_id, run_id: params.run_id, status: "unknown", message },
      };
    }
    return null;
  }
  if (value.event === "state.changed" && (params.state === "idle" || params.state === "running")) {
    return {
      event: "state.changed",
      params: { session_id: params.session_id, state: params.state },
    };
  }
  if (value.event === "approval.requested") {
    if (
      typeof params.invocation_id !== "string" ||
      typeof params.tool !== "string" ||
      !isRecord(params.arguments)
    ) {
      return null;
    }
    return {
      event: "approval.requested",
      params: {
        session_id: params.session_id,
        invocation_id: params.invocation_id,
        tool: params.tool,
        arguments: params.arguments,
      },
    };
  }
  if (value.event === "session.status") {
    if (
      params.status !== "running" &&
      params.status !== "pending_approval" &&
      params.status !== "idle" &&
      params.status !== "renamed" &&
      params.status !== "deleted"
    ) {
      return null;
    }
    if (params.status === "renamed") {
      if (typeof params.title !== "string") {
        return null;
      }
      return {
        event: "session.status",
        params: { session_id: params.session_id, status: "renamed", title: params.title },
      };
    }
    return {
      event: "session.status",
      params: { session_id: params.session_id, status: params.status },
    };
  }
  if (value.event === "queue.updated") {
    try {
      return {
        event: "queue.updated",
        params: { session_id: params.session_id, items: asQueueItems(params.items) },
      };
    } catch {
      return null;
    }
  }
  if (value.event === "tool.progress") {
    if (
      typeof params.run_id !== "string" ||
      typeof params.invocation_id !== "string" ||
      typeof params.tool !== "string" ||
      typeof params.elapsed_ms !== "number" ||
      typeof params.result_summary !== "string" ||
      !isRecord(params.arguments)
    ) {
      return null;
    }
    if (
      params.status !== "started" &&
      params.status !== "running" &&
      params.status !== "completed" &&
      params.status !== "failed"
    ) {
      return null;
    }
    return {
      event: "tool.progress",
      params: {
        session_id: params.session_id,
        run_id: params.run_id,
        invocation_id: params.invocation_id,
        tool: params.tool,
        status: params.status,
        elapsed_ms: params.elapsed_ms,
        arguments: params.arguments,
        result_summary: params.result_summary,
      },
    };
  }
  if (value.event === "note.written") {
    if (
      typeof params.write_id !== "string" ||
      typeof params.path !== "string" ||
      typeof params.summary !== "string" ||
      typeof params.sha256 !== "string"
    ) {
      return null;
    }
    return {
      event: "note.written",
      params: {
        session_id: params.session_id,
        write_id: params.write_id,
        path: params.path,
        summary: params.summary,
        sha256: params.sha256,
      },
    };
  }
  return null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}
