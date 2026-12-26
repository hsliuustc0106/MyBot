import type { Event, Message, StateSyncResult } from "../../../contracts/generated/ts/chat_c1";
import { ChatClient, RpcFailure } from "./protocol";

export type ConnectionStatus = "connecting" | "connected" | "disconnected";

export interface Draft {
  runId: string;
  lastSeq: number;
  text: string;
}

export interface SessionView {
  connection: ConnectionStatus;
  sessionTitle: string;
  messages: Message[];
  draft: Draft | null;
  busy: boolean;
  sendError: string | null;
  pendingText: string | null;
}

export class ChatSession {
  readonly view: SessionView = {
    connection: "connecting",
    sessionTitle: "",
    messages: [],
    draft: null,
    busy: false,
    sendError: null,
    pendingText: null,
  };

  private client: ChatClient | null = null;
  private reconnectTimer: number | null = null;
  private closed = false;
  private opening: Promise<void> | null = null;
  private reconciling: Promise<void> | null = null;

  constructor(
    private readonly wsUrl: string,
    private readonly token: string,
    private readonly onChange: () => void,
  ) {}

  start(): void {
    this.closed = false;
    void this.connectAndOpen();
  }

  stop(): void {
    this.closed = true;
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this.client?.close();
    this.client = null;
  }

  clearSendError(): void {
    if (this.view.sendError === null) {
      return;
    }
    this.view.sendError = null;
    this.emit();
  }

  async send(text: string): Promise<boolean> {
    const trimmed = text.trim();
    if (trimmed === "" || this.view.busy || this.view.connection !== "connected") {
      return false;
    }
    this.view.sendError = null;
    this.view.pendingText = trimmed;
    this.view.busy = true;
    this.emit();
    try {
      await this.requireClient().sendMessage(crypto.randomUUID(), trimmed);
      this.view.pendingText = null;
      await this.refreshHistory();
      return true;
    } catch (error) {
      this.view.busy = false;
      this.view.sendError = error instanceof RpcFailure ? error.message : "send failed";
      this.emit();
      return false;
    }
  }

  async retrySend(): Promise<boolean> {
    const text = this.view.pendingText;
    if (text === null || this.view.busy || this.view.connection !== "connected") {
      return false;
    }
    this.view.sendError = null;
    this.view.busy = true;
    this.emit();
    try {
      await this.requireClient().sendMessage(crypto.randomUUID(), text);
      this.view.pendingText = null;
      await this.refreshHistory();
      return true;
    } catch (error) {
      this.view.busy = false;
      this.view.sendError = error instanceof RpcFailure ? error.message : "send failed";
      this.emit();
      return false;
    }
  }

  async stopReply(): Promise<void> {
    const runId = this.view.draft?.runId ?? null;
    await this.requireClient().stopReply(runId);
  }

  async clearHistory(): Promise<void> {
    if (this.view.busy) {
      return;
    }
    await this.requireClient().clearHistory();
    this.view.messages = [];
    this.view.draft = null;
    this.emit();
  }

  async resendUnknown(text: string): Promise<boolean> {
    return this.send(text);
  }

  private async connectAndOpen(): Promise<void> {
    if (this.opening !== null) {
      return this.opening;
    }
    this.opening = this.doConnectAndOpen();
    try {
      await this.opening;
    } finally {
      this.opening = null;
    }
  }

  private async doConnectAndOpen(): Promise<void> {
    this.view.connection = "connecting";
    this.emit();
    const previousSession = this.client?.sessionId ?? undefined;
    const client = new ChatClient(
      this.wsUrl,
      this.token,
      (event) => {
        void this.handleEvent(event);
      },
      () => {
        this.handleClose();
      },
    );
    this.client = client;
    try {
      await client.connect();
      await client.openSession(previousSession);
      this.view.connection = "connected";
      this.view.sessionTitle = client.sessionId ?? "";
      await this.reconcile();
    } catch {
      this.view.connection = "disconnected";
      this.emit();
      this.scheduleReconnect();
    }
  }

  private handleClose(): void {
    if (this.closed) {
      return;
    }
    this.view.connection = "disconnected";
    this.emit();
    this.scheduleReconnect();
  }

  private scheduleReconnect(): void {
    if (this.closed || this.reconnectTimer !== null) {
      return;
    }
    this.reconnectTimer = window.setTimeout(() => {
      this.reconnectTimer = null;
      void this.connectAndOpen();
    }, 400);
  }

  private async handleEvent(event: Event): Promise<void> {
    if (event.event === "run.started") {
      this.view.busy = true;
      this.view.draft = { runId: event.params.run_id, lastSeq: 0, text: "" };
      this.emit();
      return;
    }
    if (event.event === "message.delta") {
      await this.applyDelta(event.params.run_id, event.params.seq, event.params.delta);
      return;
    }
    if (event.event === "reply.terminal") {
      this.view.draft = null;
      this.view.busy = false;
      await this.refreshHistory();
      return;
    }
    if (event.event === "state.changed") {
      this.view.busy = event.params.state === "running";
      if (event.params.state === "idle") {
        this.view.draft = null;
      }
      this.emit();
    }
  }

  private async applyDelta(runId: string, seq: number, delta: string): Promise<void> {
    if (this.reconciling !== null) {
      await this.reconciling;
      return;
    }
    const draft = this.view.draft;
    if (draft !== null && draft.runId === runId && seq <= draft.lastSeq) {
      return;
    }
    if (draft === null) {
      if (seq !== 1) {
        await this.reconcile();
        return;
      }
      this.view.draft = { runId, lastSeq: seq, text: delta };
      this.view.busy = true;
      this.emit();
      return;
    }
    if (draft.runId !== runId || seq !== draft.lastSeq + 1) {
      this.view.draft = null;
      await this.reconcile();
      return;
    }
    draft.lastSeq = seq;
    draft.text += delta;
    this.emit();
  }

  private async reconcile(): Promise<void> {
    if (this.reconciling !== null) {
      await this.reconciling;
      return;
    }
    this.reconciling = this.doReconcile();
    try {
      await this.reconciling;
    } finally {
      this.reconciling = null;
    }
  }

  private async doReconcile(): Promise<void> {
    const client = this.requireClient();
    const snapshot = await client.syncState();
    this.applySnapshot(snapshot);
    this.view.messages = await client.listMessages();
    this.emit();
  }

  private applySnapshot(snapshot: StateSyncResult): void {
    this.view.busy = snapshot.state === "running";
    if (snapshot.active_run === null) {
      this.view.draft = null;
      return;
    }
    this.view.draft = {
      runId: snapshot.active_run.run_id,
      lastSeq: snapshot.active_run.last_seq,
      text: snapshot.active_run.draft_text,
    };
  }

  private async refreshHistory(): Promise<void> {
    this.view.messages = await this.requireClient().listMessages();
    this.emit();
  }

  private requireClient(): ChatClient {
    if (this.client === null) {
      throw new Error("client is not ready");
    }
    return this.client;
  }

  private emit(): void {
    this.onChange();
  }
}
