import type { Event, Message, StateSyncResult } from "../../../contracts/generated/ts/chat_c1";
import {
  ChatClient,
  RpcFailure,
  type ApprovalView,
  type QueueItemView,
  type SessionSummaryView,
} from "./protocol";
import { TodoClient, httpBaseFromWs, type TodoItemView } from "./todos";

export type ConnectionStatus = "connecting" | "connected" | "disconnected";

export interface Draft {
  runId: string;
  lastSeq: number;
  text: string;
}

export interface ToolRow {
  invocationId: string;
  tool: string;
  status: string;
  elapsedMs: number;
  argumentsText: string;
  resultSummary: string;
  expanded: boolean;
}

export interface NoteCard {
  writeId: string;
  path: string;
  summary: string;
  sha256: string;
  state: "written" | "undone" | "conflict";
  error: string | null;
}

export interface SessionBadge {
  session_id: string;
  title: string;
  status: "idle" | "running" | "pending_approval";
  unread: boolean;
}

export interface SessionView {
  connection: ConnectionStatus;
  sessionTitle: string;
  messages: Message[];
  draft: Draft | null;
  busy: boolean;
  sendError: string | null;
  pendingText: string | null;
  sessions: SessionBadge[];
  approvals: ApprovalView[];
  resolving: Record<string, boolean>;
  notes: NoteCard[];
  tools: ToolRow[];
  queue: QueueItemView[];
  todos: TodoItemView[];
  dueTodos: TodoItemView[];
  deleteTarget: string | null;
  renameTarget: string | null;
  focusSessionId: string;
}

const FOCUS_KEY = "mybot.ui.focus";
const NOTES_KEY = "mybot.ui.notes";
const TOOLS_KEY = "mybot.ui.tools";

export class ChatSession {
  readonly view: SessionView = {
    connection: "connecting",
    sessionTitle: "",
    messages: [],
    draft: null,
    busy: false,
    sendError: null,
    pendingText: null,
    sessions: [],
    approvals: [],
    resolving: {},
    notes: [],
    tools: [],
    queue: [],
    todos: [],
    dueTodos: [],
    deleteTarget: null,
    renameTarget: null,
    focusSessionId: "",
  };

  private client: ChatClient | null = null;
  private reconnectTimer: number | null = null;
  private todoTimer: number | null = null;
  private closed = false;
  private opening: Promise<void> | null = null;
  private reconciling: Promise<void> | null = null;
  private readonly approvalOps = new Map<string, string>();
  private readonly undoOps = new Map<string, string>();
  private readonly unread = new Set<string>();
  private readonly notesBySession = new Map<string, NoteCard[]>();
  private readonly toolsBySession = new Map<string, ToolRow[]>();
  private readonly pendingApprovals = new Map<string, { sessionId: string; decision: "approve" | "deny" }>();
  private readonly flushingApprovals = new Set<string>();
  private readonly missedApprovalFlush = new Set<string>();
  private readonly todos: TodoClient;

  constructor(
    private readonly wsUrl: string,
    private readonly token: string,
    private readonly onChange: () => void,
  ) {
    this.todos = new TodoClient(httpBaseFromWs(wsUrl), token);
  }

  start(): void {
    this.closed = false;
    this.loadCardsFromStorage();
    void this.connectAndOpen();
  }

  stop(): void {
    this.closed = true;
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.todoTimer !== null) {
      window.clearInterval(this.todoTimer);
      this.todoTimer = null;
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
    if (trimmed === "" || this.view.connection !== "connected") {
      return false;
    }
    if (this.view.busy) {
      return this.queueSend(trimmed);
    }
    this.view.sendError = null;
    this.view.pendingText = trimmed;
    this.emit();
    try {
      await this.requireClient().sendMessage(crypto.randomUUID(), trimmed);
      this.view.busy = true;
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

  async queueSend(text: string): Promise<boolean> {
    const trimmed = text.trim();
    if (trimmed === "" || this.view.connection !== "connected") {
      return false;
    }
    this.view.sendError = null;
    this.emit();
    try {
      const result = await this.requireClient().sendMessage(crypto.randomUUID(), trimmed, "queue");
      if ("queue_id" in result) {
        this.view.queue = await this.requireClient().listQueue();
        this.emit();
      } else {
        this.view.busy = true;
        await this.refreshHistory();
      }
      return true;
    } catch (error) {
      this.view.sendError = error instanceof RpcFailure ? error.message : "send failed";
      this.emit();
      return false;
    }
  }

  async interruptSend(text: string): Promise<boolean> {
    const trimmed = text.trim();
    if (trimmed === "" || this.view.connection !== "connected") {
      return false;
    }
    this.view.sendError = null;
    this.view.pendingText = trimmed;
    this.emit();
    try {
      await this.requireClient().sendMessage(crypto.randomUUID(), trimmed, "interrupt");
      this.view.pendingText = null;
      await this.refreshHistory();
      return true;
    } catch (error) {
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
    this.emit();
    try {
      await this.requireClient().sendMessage(crypto.randomUUID(), text);
      this.view.busy = true;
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
    this.view.notes = [];
    this.view.tools = [];
    this.storeCards();
    this.emit();
  }

  async resendUnknown(text: string): Promise<boolean> {
    return this.send(text);
  }

  async createSession(): Promise<void> {
    const created = await this.requireClient().createSession(crypto.randomUUID());
    await this.refreshSessions();
    await this.switchSession(created.session_id);
  }

  async switchSession(sessionId: string): Promise<void> {
    const client = this.requireClient();
    client.focus(sessionId);
    window.sessionStorage.setItem(FOCUS_KEY, sessionId);
    this.unread.delete(sessionId);
    this.restoreCards(sessionId);
    this.view.approvals = [];
    this.view.queue = [];
    this.view.draft = null;
    await this.reconcile();
    this.syncTitle();
  }

  beginRename(sessionId: string): void {
    this.view.renameTarget = sessionId;
    this.emit();
  }

  cancelRename(): void {
    this.view.renameTarget = null;
    this.emit();
  }

  async renameSession(sessionId: string, title: string): Promise<void> {
    const trimmed = title.trim();
    if (trimmed === "") {
      this.view.renameTarget = null;
      this.emit();
      return;
    }
    await this.requireClient().renameSession(sessionId, trimmed, crypto.randomUUID());
    this.view.renameTarget = null;
    await this.refreshSessions();
    this.syncTitle();
  }

  askDelete(sessionId: string): void {
    this.view.deleteTarget = sessionId;
    this.emit();
  }

  cancelDelete(): void {
    this.view.deleteTarget = null;
    this.emit();
  }

  async confirmDelete(): Promise<void> {
    const target = this.view.deleteTarget;
    if (target === null) {
      return;
    }
    const client = this.requireClient();
    try {
      await client.deleteSession(target, crypto.randomUUID());
    } catch (error) {
      this.view.sendError = error instanceof RpcFailure ? error.message : "delete failed";
      this.emit();
      return;
    }
    this.view.deleteTarget = null;
    this.unread.delete(target);
    this.dropCards(target);
    this.dropPendingApprovals(target);
    await this.refreshSessions();
    if (client.sessionId === target || this.view.sessions.every((item) => item.session_id !== client.sessionId)) {
      const next = this.view.sessions[0];
      if (next !== undefined) {
        await this.switchSession(next.session_id);
        return;
      }
    }
    this.emit();
  }

  async resolveApproval(invocationId: string, decision: "approve" | "deny"): Promise<void> {
    if (this.view.resolving[invocationId] === true) {
      return;
    }
    const approval = this.view.approvals.find((item) => item.invocation_id === invocationId);
    const sessionId = approval?.session_id ?? this.client?.sessionId ?? "";
    if (sessionId === "") {
      return;
    }
    if (this.view.busy) {
      this.pendingApprovals.set(invocationId, { sessionId, decision });
      this.view.resolving = { ...this.view.resolving, [invocationId]: true };
      this.emit();
      return;
    }
    await this.submitApproval(sessionId, invocationId, decision);
  }

  async undoNote(writeId: string): Promise<void> {
    const existing = this.undoOps.get(writeId) ?? crypto.randomUUID();
    this.undoOps.set(writeId, existing);
    try {
      await this.requireClient().undoNote(writeId, existing);
      this.view.notes = this.view.notes.map((note) =>
        note.writeId === writeId ? { ...note, state: "undone", error: null } : note,
      );
    } catch (error) {
      const conflict = error instanceof RpcFailure && error.code === "CONFLICT";
      this.view.notes = this.view.notes.map((note) =>
        note.writeId === writeId
          ? {
              ...note,
              state: conflict ? "conflict" : note.state,
              error: conflict ? "conflict" : error instanceof RpcFailure ? error.message : "undo failed",
            }
          : note,
      );
    }
    this.storeCards();
    this.emit();
  }

  toggleTool(invocationId: string): void {
    this.view.tools = this.view.tools.map((row) =>
      row.invocationId === invocationId ? { ...row, expanded: !row.expanded } : row,
    );
    this.storeCards();
    this.emit();
  }

  async editQueueItem(queueId: string, text: string): Promise<void> {
    const trimmed = text.trim();
    if (trimmed === "") {
      return;
    }
    await this.requireClient().editQueue(queueId, trimmed, crypto.randomUUID());
    this.view.queue = await this.requireClient().listQueue();
    this.emit();
  }

  async cancelQueueItem(queueId: string): Promise<void> {
    await this.requireClient().cancelQueue(queueId, crypto.randomUUID());
    this.view.queue = await this.requireClient().listQueue();
    this.emit();
  }

  async completeTodo(todoId: string): Promise<void> {
    await this.todos.markDone(todoId);
    await this.refreshTodos();
  }

  async refreshTodos(): Promise<void> {
    try {
      this.view.todos = await this.todos.listOpen();
      this.view.dueTodos = await this.todos.listDue();
      this.emit();
    } catch {
      return;
    }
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
    const stored = window.sessionStorage.getItem(FOCUS_KEY);
    const previousSession = this.client?.sessionId ?? stored ?? undefined;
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
      try {
        await client.openSession(previousSession ?? undefined);
      } catch {
        await client.openSession();
      }
      this.view.connection = "connected";
      if (client.sessionId !== null) {
        window.sessionStorage.setItem(FOCUS_KEY, client.sessionId);
        this.view.focusSessionId = client.sessionId;
      }
      await this.reconcile();
      this.startTodoPoll();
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

  private startTodoPoll(): void {
    if (this.todoTimer !== null) {
      return;
    }
    this.todoTimer = window.setInterval(() => {
      void this.refreshTodos();
    }, 4000);
  }

  private async handleEvent(event: Event): Promise<void> {
    const focus = this.client?.sessionId ?? null;
    if (event.event === "session.status") {
      await this.applySessionStatus(event.params.session_id, event.params.status, event.params.title);
      return;
    }
    if (focus !== null && event.params.session_id !== focus) {
      return;
    }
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
      await this.refreshQueue();
      await this.refreshApprovals();
      await this.flushPendingApprovals(event.params.session_id);
      return;
    }
    if (event.event === "state.changed") {
      this.view.busy = event.params.state === "running";
      if (event.params.state === "idle") {
        this.view.draft = null;
        await this.flushPendingApprovals(event.params.session_id);
      }
      this.emit();
      return;
    }
    if (event.event === "approval.requested") {
      this.upsertApproval({
        session_id: event.params.session_id,
        invocation_id: event.params.invocation_id,
        tool: event.params.tool,
        arguments: event.params.arguments,
      });
      return;
    }
    if (event.event === "queue.updated") {
      this.view.queue = event.params.items.map((item) => ({
        queue_id: item.queue_id,
        operation_id: item.operation_id,
        text: item.text,
        position: item.position,
      }));
      this.emit();
      return;
    }
    if (event.event === "tool.progress") {
      this.upsertTool(event.params);
      return;
    }
    if (event.event === "note.written") {
      this.upsertNote({
        writeId: event.params.write_id,
        path: event.params.path,
        summary: event.params.summary,
        sha256: event.params.sha256,
        state: "written",
        error: null,
      });
    }
  }

  private async applySessionStatus(
    sessionId: string,
    status: string,
    title: string | undefined,
  ): Promise<void> {
    if (status === "deleted") {
      this.view.sessions = this.view.sessions.filter((item) => item.session_id !== sessionId);
      this.unread.delete(sessionId);
      this.dropCards(sessionId);
      this.dropPendingApprovals(sessionId);
      if (this.client?.sessionId === sessionId) {
        const next = this.view.sessions[0];
        if (next !== undefined) {
          await this.switchSession(next.session_id);
          return;
        }
      }
      this.emit();
      return;
    }
    const focus = this.client?.sessionId;
    this.view.sessions = this.view.sessions.map((item) => {
      if (item.session_id !== sessionId) {
        return item;
      }
      const nextStatus =
        status === "renamed"
          ? item.status
          : status === "running" || status === "pending_approval" || status === "idle"
            ? status
            : item.status;
      const unread =
        sessionId !== focus && (status === "idle" || status === "pending_approval")
          ? true
          : item.unread;
      if (unread) {
        this.unread.add(sessionId);
      }
      return {
        ...item,
        title: status === "renamed" && title !== undefined ? title : item.title,
        status: nextStatus,
        unread: sessionId === focus ? false : unread || item.unread,
      };
    });
    if (this.view.sessions.every((item) => item.session_id !== sessionId) && status !== "deleted") {
      await this.refreshSessions();
      return;
    }
    this.syncTitle();
    this.emit();
    if (status === "idle" || status === "pending_approval") {
      await this.flushPendingApprovals(sessionId);
    }
  }

  private upsertApproval(approval: ApprovalView): void {
    const rest = this.view.approvals.filter((item) => item.invocation_id !== approval.invocation_id);
    this.view.approvals = [...rest, approval];
    this.emit();
  }

  private upsertTool(params: {
    invocation_id: string;
    tool: string;
    status: string;
    elapsed_ms: number;
    arguments: Record<string, unknown>;
    result_summary: string;
  }): void {
    const previous = this.view.tools.find((row) => row.invocationId === params.invocation_id);
    const next: ToolRow = {
      invocationId: params.invocation_id,
      tool: params.tool,
      status: params.status,
      elapsedMs: params.elapsed_ms,
      argumentsText: JSON.stringify(params.arguments),
      resultSummary: params.result_summary,
      expanded: previous?.expanded ?? false,
    };
    this.view.tools = [
      ...this.view.tools.filter((row) => row.invocationId !== params.invocation_id),
      next,
    ];
    this.storeCards();
    this.emit();
  }

  private upsertNote(note: NoteCard): void {
    this.view.notes = [...this.view.notes.filter((item) => item.writeId !== note.writeId), note];
    this.storeCards();
    this.emit();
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
    if (client.hasFeature("session.multi")) {
      await this.refreshSessions();
      const focus = window.sessionStorage.getItem(FOCUS_KEY);
      if (focus !== null && this.view.sessions.some((item) => item.session_id === focus)) {
        client.focus(focus);
      }
    }
    const snapshot = await client.syncState();
    this.applySnapshot(snapshot);
    this.view.messages = await client.listMessages();
    await this.refreshApprovals();
    await this.refreshQueue();
    await this.refreshTodos();
    this.restoreCards(client.sessionId ?? "");
    this.syncTitle();
    this.emit();
    if (!this.view.busy) {
      await this.flushPendingApprovals(client.sessionId ?? "");
    }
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

  private async refreshSessions(): Promise<void> {
    const client = this.requireClient();
    if (!client.hasFeature("session.multi")) {
      this.view.sessions = [];
      return;
    }
    const listed = await client.listSessions();
    const focus = client.sessionId;
    this.view.sessions = listed.map((item: SessionSummaryView) => ({
      session_id: item.session_id,
      title: item.title,
      status: item.status,
      unread: item.session_id !== focus && this.unread.has(item.session_id),
    }));
  }

  private async refreshApprovals(): Promise<void> {
    const client = this.requireClient();
    if (!client.hasFeature("host.approval")) {
      this.view.approvals = [];
      return;
    }
    this.view.approvals = await client.listApprovals();
  }

  private async refreshQueue(): Promise<void> {
    const client = this.requireClient();
    if (!client.hasFeature("turn.queue")) {
      this.view.queue = [];
      return;
    }
    this.view.queue = await client.listQueue();
  }

  private syncTitle(): void {
    const focus = this.client?.sessionId ?? "";
    const current = this.view.sessions.find((item) => item.session_id === focus);
    this.view.sessionTitle = current?.title ?? focus;
    this.view.focusSessionId = focus;
  }

  private async submitApproval(
    sessionId: string,
    invocationId: string,
    decision: "approve" | "deny",
  ): Promise<"ok" | "busy" | "error"> {
    const existing = this.approvalOps.get(invocationId) ?? crypto.randomUUID();
    this.approvalOps.set(invocationId, existing);
    this.view.resolving = { ...this.view.resolving, [invocationId]: true };
    this.emit();
    let outcome: "ok" | "busy" | "error" = "ok";
    try {
      await this.requireClient().resolveApproval(invocationId, decision, existing, sessionId);
      this.pendingApprovals.delete(invocationId);
      if (this.client?.sessionId === sessionId) {
        this.view.approvals = this.view.approvals.filter((item) => item.invocation_id !== invocationId);
      }
      await this.refreshSessions();
    } catch (error) {
      if (error instanceof RpcFailure && error.code === "BUSY") {
        this.pendingApprovals.set(invocationId, { sessionId, decision });
        outcome = "busy";
      } else {
        this.pendingApprovals.delete(invocationId);
        this.view.sendError = error instanceof RpcFailure ? error.message : "approval failed";
        outcome = "error";
      }
    } finally {
      if (outcome !== "busy") {
        const next = { ...this.view.resolving };
        delete next[invocationId];
        this.view.resolving = next;
      }
      this.emit();
    }
    return outcome;
  }

  private async flushPendingApprovals(sessionId: string): Promise<void> {
    if (sessionId === "") {
      return;
    }
    if (this.flushingApprovals.has(sessionId)) {
      this.missedApprovalFlush.add(sessionId);
      return;
    }
    this.flushingApprovals.add(sessionId);
    let blocked = false;
    try {
      while (!this.sessionIsRunning(sessionId)) {
        let invocationId = "";
        let decision: "approve" | "deny" | null = null;
        for (const [pendingId, pending] of this.pendingApprovals) {
          if (pending.sessionId !== sessionId) {
            continue;
          }
          invocationId = pendingId;
          decision = pending.decision;
          break;
        }
        if (invocationId === "" || decision === null) {
          break;
        }
        const outcome = await this.submitApproval(sessionId, invocationId, decision);
        if (outcome === "busy") {
          blocked = true;
          break;
        }
      }
    } finally {
      this.flushingApprovals.delete(sessionId);
      const missed = this.missedApprovalFlush.delete(sessionId);
      if (
        !this.sessionIsRunning(sessionId) &&
        this.hasPendingApproval(sessionId) &&
        (missed || !blocked)
      ) {
        queueMicrotask(() => {
          void this.flushPendingApprovals(sessionId);
        });
      }
    }
  }

  private hasPendingApproval(sessionId: string): boolean {
    for (const pending of this.pendingApprovals.values()) {
      if (pending.sessionId === sessionId) {
        return true;
      }
    }
    return false;
  }

  private sessionIsRunning(sessionId: string): boolean {
    if (this.client?.sessionId === sessionId) {
      return this.view.busy;
    }
    const item = this.view.sessions.find((entry) => entry.session_id === sessionId);
    if (item === undefined) {
      return true;
    }
    return item.status === "running";
  }

  private dropPendingApprovals(sessionId: string): void {
    const nextResolving = { ...this.view.resolving };
    for (const [invocationId, pending] of this.pendingApprovals) {
      if (pending.sessionId !== sessionId) {
        continue;
      }
      this.pendingApprovals.delete(invocationId);
      delete nextResolving[invocationId];
    }
    this.missedApprovalFlush.delete(sessionId);
    this.view.resolving = nextResolving;
  }

  private storeCards(): void {
    const sessionId = this.client?.sessionId;
    if (sessionId === null || sessionId === undefined || sessionId === "") {
      return;
    }
    this.notesBySession.set(sessionId, this.view.notes);
    this.toolsBySession.set(sessionId, this.view.tools);
    this.writeStorage(NOTES_KEY, Object.fromEntries(this.notesBySession));
    this.writeStorage(TOOLS_KEY, Object.fromEntries(this.toolsBySession));
  }

  private restoreCards(sessionId: string): void {
    if (sessionId === "") {
      this.view.notes = [];
      this.view.tools = [];
      return;
    }
    this.view.notes = this.notesBySession.get(sessionId) ?? [];
    this.view.tools = this.toolsBySession.get(sessionId) ?? [];
  }

  private dropCards(sessionId: string): void {
    this.notesBySession.delete(sessionId);
    this.toolsBySession.delete(sessionId);
    this.writeStorage(NOTES_KEY, Object.fromEntries(this.notesBySession));
    this.writeStorage(TOOLS_KEY, Object.fromEntries(this.toolsBySession));
  }

  private loadCardsFromStorage(): void {
    this.readStorage(NOTES_KEY, this.notesBySession, asNoteCard);
    this.readStorage(TOOLS_KEY, this.toolsBySession, asToolRow);
  }

  private writeStorage(key: string, value: unknown): void {
    try {
      window.sessionStorage.setItem(key, JSON.stringify(value));
    } catch {
      return;
    }
  }

  private readStorage<T>(
    key: string,
    target: Map<string, T[]>,
    parse: (value: unknown) => T | null,
  ): void {
    try {
      const raw = window.sessionStorage.getItem(key);
      if (raw === null || raw === "") {
        return;
      }
      const loaded: unknown = JSON.parse(raw);
      if (!isRecord(loaded)) {
        return;
      }
      for (const [sessionId, items] of Object.entries(loaded)) {
        if (!Array.isArray(items)) {
          continue;
        }
        const parsed: T[] = [];
        for (const item of items) {
          const next = parse(item);
          if (next !== null) {
            parsed.push(next);
          }
        }
        target.set(sessionId, parsed);
      }
    } catch {
      return;
    }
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

function asNoteCard(value: unknown): NoteCard | null {
  if (!isRecord(value) || typeof value.writeId !== "string" || typeof value.path !== "string") {
    return null;
  }
  if (typeof value.summary !== "string" || typeof value.sha256 !== "string") {
    return null;
  }
  if (value.state !== "written" && value.state !== "undone" && value.state !== "conflict") {
    return null;
  }
  const error = value.error === null || typeof value.error === "string" ? value.error : null;
  return {
    writeId: value.writeId,
    path: value.path,
    summary: value.summary,
    sha256: value.sha256,
    state: value.state,
    error,
  };
}

function asToolRow(value: unknown): ToolRow | null {
  if (!isRecord(value) || typeof value.invocationId !== "string" || typeof value.tool !== "string") {
    return null;
  }
  if (
    typeof value.status !== "string" ||
    typeof value.elapsedMs !== "number" ||
    typeof value.argumentsText !== "string" ||
    typeof value.resultSummary !== "string" ||
    typeof value.expanded !== "boolean"
  ) {
    return null;
  }
  return {
    invocationId: value.invocationId,
    tool: value.tool,
    status: value.status,
    elapsedMs: value.elapsedMs,
    argumentsText: value.argumentsText,
    resultSummary: value.resultSummary,
    expanded: value.expanded,
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}
