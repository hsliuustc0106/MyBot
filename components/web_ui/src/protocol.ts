import {
  PROTOCOL,
  type Event,
  type Message,
  type MessageListResult,
  type ReplyStopResult,
  type SessionOpenResult,
  type StateSyncResult,
} from "../../../contracts/generated/ts/chat_c1";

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

export class ChatClient {
  private socket: WebSocket | null = null;
  private nextId = 1;
  private readonly pending = new Map<string, Pending>();
  sessionId: string | null = null;

  constructor(
    private readonly wsUrl: string,
    private readonly token: string,
    private readonly onEvent: (event: Event) => void,
    private readonly onClose: () => void,
  ) {}

  get connected(): boolean {
    return this.socket !== null && this.socket.readyState === WebSocket.OPEN;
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
      features: [],
    };
    if (sessionId !== undefined) {
      params.session_id = sessionId;
    }
    const result = await this.request("session.open", params);
    const opened = asSessionOpen(result);
    this.sessionId = opened.session_id;
    return opened;
  }

  async listMessages(): Promise<Message[]> {
    const result = await this.request("message.list", { session_id: this.requireSession() });
    return asMessageList(result).messages;
  }

  async sendMessage(operationId: string, text: string): Promise<void> {
    await this.request("message.send", {
      session_id: this.requireSession(),
      operation_id: operationId,
      text,
    });
  }

  async stopReply(runId: string | null): Promise<ReplyStopResult> {
    const params: Record<string, unknown> = { session_id: this.requireSession() };
    if (runId !== null) {
      params.run_id = runId;
    }
    return asStop(await this.request("reply.stop", params));
  }

  async syncState(): Promise<StateSyncResult> {
    return asStateSync(await this.request("state.sync", { session_id: this.requireSession() }));
  }

  async clearHistory(): Promise<void> {
    await this.request("history.clear", { session_id: this.requireSession() });
  }

  private requireSession(): string {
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
  return null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}
