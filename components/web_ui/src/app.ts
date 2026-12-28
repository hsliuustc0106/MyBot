import type { Message } from "../../../contracts/generated/ts/chat_c1";
import { ChatSession } from "./session";
import { strings } from "./strings";

export function mountApp(root: HTMLElement, session: ChatSession, setRender: (render: () => void) => void): void {
  let composerText = "";
  let renameDraft: string | null = null;
  const queueDrafts = new Map<string, string>();
  let rendering = false;
  const render = (): void => {
    const active = document.activeElement;
    const keepComposer = active instanceof HTMLTextAreaElement && active.dataset.testid === "composer-input";
    const keepRename = active instanceof HTMLInputElement && active.dataset.testid === "session-rename-input";
    const keepQueue = active instanceof HTMLInputElement && active.dataset.queueEdit === "1";
    const selectionStart =
      keepComposer && active instanceof HTMLTextAreaElement
        ? active.selectionStart
        : keepRename || keepQueue
          ? (active as HTMLInputElement).selectionStart
          : null;
    const selectionEnd =
      keepComposer && active instanceof HTMLTextAreaElement
        ? active.selectionEnd
        : keepRename || keepQueue
          ? (active as HTMLInputElement).selectionEnd
          : null;
    const activeTestId = active instanceof HTMLElement ? active.dataset.testid : undefined;
    const queueId = active instanceof HTMLElement ? active.dataset.queueId : undefined;
    const renameInput = root.querySelector("[data-testid=session-rename-input]");
    if (session.view.renameTarget === null) {
      renameDraft = null;
    } else if (renameInput instanceof HTMLInputElement) {
      renameDraft = renameInput.value;
    }
    const liveQueueIds = new Set(session.view.queue.map((item) => item.queue_id));
    for (const draftId of [...queueDrafts.keys()]) {
      if (!liveQueueIds.has(draftId)) {
        queueDrafts.delete(draftId);
      }
    }
    for (const field of root.querySelectorAll("[data-testid=queue-edit]")) {
      if (field instanceof HTMLInputElement && field.dataset.queueId !== undefined) {
        queueDrafts.set(field.dataset.queueId, field.value);
      }
    }
    rendering = true;
    root.replaceChildren(renderShell(session, composerText, renameDraft, queueDrafts));
    bind(
      root,
      session,
      (value) => {
        composerText = value;
      },
      () => {
        composerText = "";
      },
      () => rendering,
      (value) => {
        renameDraft = value;
      },
      (draftId, value) => {
        queueDrafts.set(draftId, value);
      },
    );
    const thread = root.querySelector("[data-testid=chat-thread]");
    if (thread instanceof HTMLElement) {
      thread.scrollTop = thread.scrollHeight;
    }
    if (keepComposer) {
      const input = root.querySelector("[data-testid=composer-input]");
      if (input instanceof HTMLTextAreaElement) {
        input.focus();
        if (selectionStart !== null && selectionEnd !== null) {
          input.setSelectionRange(selectionStart, selectionEnd);
        }
      }
    } else if (keepRename) {
      const input = root.querySelector("[data-testid=session-rename-input]");
      if (input instanceof HTMLInputElement) {
        input.focus();
        if (selectionStart !== null && selectionEnd !== null) {
          input.setSelectionRange(selectionStart, selectionEnd);
        }
      }
    } else if (keepQueue && queueId !== undefined) {
      const input = root.querySelector(`[data-queue-id="${cssEscape(queueId)}"]`);
      if (input instanceof HTMLInputElement) {
        input.focus();
        if (selectionStart !== null && selectionEnd !== null) {
          input.setSelectionRange(selectionStart, selectionEnd);
        }
      }
    } else if (activeTestId !== undefined) {
      const restored = root.querySelector(`[data-testid="${cssEscape(activeTestId)}"]`);
      if (restored instanceof HTMLElement) {
        restored.focus();
      }
    }
    rendering = false;
  };
  setRender(render);
  session.start();
  window.addEventListener("beforeunload", () => {
    session.stop();
  });
  render();
}

function renderShell(
  session: ChatSession,
  composerText: string,
  renameDraft: string | null,
  queueDrafts: Map<string, string>,
): HTMLElement {
  const shell = document.createElement("div");
  shell.className = "shell";
  const body = document.createElement("div");
  body.className = "workspace";
  const main = document.createElement("div");
  main.className = "main";
  main.append(
    renderTopBar(session),
    renderDueBanner(session),
    renderThread(session),
    renderQueue(session, queueDrafts),
    renderComposer(session, composerText),
  );
  body.append(renderSidebar(session, renameDraft), main, renderTodos(session));
  shell.append(body);
  if (session.view.deleteTarget !== null) {
    shell.append(renderDeleteConfirm(session));
  }
  return shell;
}

function renderSidebar(session: ChatSession, renameDraft: string | null): HTMLElement {
  const side = document.createElement("aside");
  side.className = "sidebar";
  side.dataset.testid = "session-sidebar";
  const create = document.createElement("button");
  create.type = "button";
  create.dataset.testid = "session-create";
  create.textContent = strings.newSession;
  create.disabled = session.view.connection !== "connected";
  side.append(create);
  for (const item of session.view.sessions) {
    const row = document.createElement("div");
    row.className = item.session_id === session.view.focusSessionId ? "session-item active" : "session-item";
    row.dataset.testid = "session-item";
    row.dataset.sessionId = item.session_id;
    if (session.view.renameTarget === item.session_id) {
      const input = document.createElement("input");
      input.dataset.testid = "session-rename-input";
      input.value = renameDraft ?? item.title;
      row.append(input);
    } else {
      const title = document.createElement("button");
      title.type = "button";
      title.className = "session-title";
      title.dataset.testid = "session-switch";
      title.dataset.sessionId = item.session_id;
      title.textContent = item.title;
      row.append(title);
    }
    const badge = document.createElement("span");
    badge.className = "badge";
    badge.dataset.testid = "session-badge";
    badge.textContent = badgeLabel(item.status, item.unread);
    const rename = document.createElement("button");
    rename.type = "button";
    rename.dataset.testid = "session-rename";
    rename.dataset.sessionId = item.session_id;
    rename.textContent = strings.renameSession;
    const remove = document.createElement("button");
    remove.type = "button";
    remove.dataset.testid = "session-delete";
    remove.dataset.sessionId = item.session_id;
    remove.textContent = strings.deleteSession;
    row.append(badge, rename, remove);
    side.append(row);
  }
  return side;
}

function renderDeleteConfirm(session: ChatSession): HTMLElement {
  const overlay = document.createElement("div");
  overlay.className = "overlay";
  overlay.dataset.testid = "session-delete-confirm";
  const box = document.createElement("div");
  box.className = "dialog";
  const text = document.createElement("p");
  text.textContent = strings.confirmDelete;
  const yes = document.createElement("button");
  yes.type = "button";
  yes.dataset.testid = "session-delete-yes";
  yes.textContent = strings.deleteSession;
  const no = document.createElement("button");
  no.type = "button";
  no.dataset.testid = "session-delete-no";
  no.textContent = strings.cancel;
  box.append(text, yes, no);
  overlay.append(box);
  void session;
  return overlay;
}

function renderTopBar(session: ChatSession): HTMLElement {
  const bar = document.createElement("header");
  bar.className = "topbar";
  const title = document.createElement("div");
  title.className = "title";
  title.textContent = session.view.sessionTitle === "" ? strings.sessionTitle : session.view.sessionTitle;
  const status = document.createElement("div");
  status.dataset.testid = "connection-status";
  status.className = "status";
  status.textContent = connectionLabel(session.view.connection);
  const clear = document.createElement("button");
  clear.type = "button";
  clear.className = "clear";
  clear.dataset.testid = "history-clear";
  clear.textContent = strings.clearHistory;
  clear.disabled = session.view.busy || session.view.connection !== "connected";
  bar.append(title, status, clear);
  return bar;
}

function renderDueBanner(session: ChatSession): HTMLElement {
  const banner = document.createElement("div");
  banner.className = "due-banner";
  banner.dataset.testid = "todo-due-banner";
  if (session.view.dueTodos.length === 0) {
    banner.hidden = true;
    return banner;
  }
  banner.textContent = `${strings.dueBanner}：${session.view.dueTodos.map((item) => item.title).join("、")}`;
  return banner;
}

function renderThread(session: ChatSession): HTMLElement {
  const thread = document.createElement("main");
  thread.className = "thread";
  thread.dataset.testid = "chat-thread";
  const items = session.view.messages;
  if (items.length > 0 || session.view.draft !== null || session.view.tools.length > 0 || session.view.notes.length > 0) {
    const separator = document.createElement("div");
    separator.className = "time-separator";
    separator.dataset.testid = "time-separator";
    separator.textContent = formatNow();
    thread.append(separator);
  }
  items.forEach((message, index) => {
    thread.append(renderMessage(session, message, index, lastUserText(items, index)));
  });
  for (const tool of session.view.tools) {
    thread.append(renderTool(tool));
  }
  for (const note of session.view.notes) {
    thread.append(renderNote(note));
  }
  for (const approval of session.view.approvals) {
    thread.append(renderApproval(session, approval));
  }
  if (session.view.draft !== null) {
    thread.append(renderDraft(session.view.draft.text, items.length));
  }
  return thread;
}

function renderMessage(
  session: ChatSession,
  message: Message,
  index: number,
  userText: string | null,
): HTMLElement {
  const row = document.createElement("article");
  row.className = message.role === "user" ? "row user" : "row assistant";
  row.dataset.testid = `message-${message.role}-${index}`;
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  if (message.role === "user") {
    bubble.textContent = message.text;
    row.append(bubble);
    return row;
  }
  const state = document.createElement("div");
  state.className = message.status === "cancelled" ? "state interrupted" : "state";
  state.dataset.testid = "message-state";
  if (message.status === "completed") {
    state.textContent = strings.completed;
    bubble.append(state, textNode(message.text));
  } else if (message.status === "cancelled") {
    state.textContent = strings.cancelled;
    bubble.append(state);
  } else if (message.status === "failed") {
    state.textContent = strings.failed;
    bubble.append(state, textNode(message.error.message));
  } else {
    state.textContent = strings.unknownResult;
    bubble.append(state);
    if (userText !== null) {
      const resend = document.createElement("button");
      resend.type = "button";
      resend.dataset.testid = "message-resend";
      resend.textContent = strings.resend;
      resend.dataset.resendText = userText;
      resend.disabled = session.view.busy || session.view.connection !== "connected";
      bubble.append(resend);
    }
  }
  row.append(bubble);
  return row;
}

function renderDraft(text: string, index: number): HTMLElement {
  const row = document.createElement("article");
  row.className = "row assistant";
  row.dataset.testid = `message-assistant-${index}`;
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  const state = document.createElement("div");
  state.className = "state";
  state.dataset.testid = "message-state";
  state.textContent = strings.streaming;
  bubble.append(state, textNode(text));
  row.append(bubble);
  return row;
}

function renderTool(tool: ChatSession["view"]["tools"][number]): HTMLElement {
  const row = document.createElement("div");
  row.className = "tool-row";
  row.dataset.testid = "tool-row";
  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "tool-toggle";
  toggle.dataset.testid = "tool-row-toggle";
  toggle.dataset.invocationId = tool.invocationId;
  toggle.textContent = `${tool.tool} · ${tool.status} · ${tool.elapsedMs}ms`;
  row.append(toggle);
  if (tool.expanded) {
    const detail = document.createElement("pre");
    detail.className = "tool-detail";
    detail.dataset.testid = "tool-row-detail";
    detail.textContent = `${tool.argumentsText}\n${tool.resultSummary}`;
    row.append(detail);
  }
  return row;
}

function renderNote(note: ChatSession["view"]["notes"][number]): HTMLElement {
  const card = document.createElement("article");
  card.className = "card note-card";
  card.dataset.testid = "note-card";
  card.dataset.writeId = note.writeId;
  const title = document.createElement("div");
  title.className = "card-title";
  title.textContent = strings.noteWritten;
  const path = document.createElement("div");
  path.dataset.testid = "note-path";
  path.textContent = note.path;
  const summary = document.createElement("div");
  summary.dataset.testid = "note-summary";
  summary.textContent = note.summary;
  card.append(title, path, summary);
  if (note.state === "written" || note.state === "conflict") {
    const undo = document.createElement("button");
    undo.type = "button";
    undo.dataset.testid = "note-undo";
    undo.dataset.writeId = note.writeId;
    undo.textContent = strings.undo;
    card.append(undo);
  }
  if (note.state === "undone") {
    const state = document.createElement("div");
    state.dataset.testid = "note-state";
    state.textContent = strings.undone;
    card.append(state);
  }
  if (note.state === "conflict") {
    const error = document.createElement("div");
    error.className = "card-error";
    error.dataset.testid = "note-undo-error";
    error.textContent = strings.undoConflict;
    card.append(error);
  }
  return card;
}

function renderApproval(session: ChatSession, approval: ChatSession["view"]["approvals"][number]): HTMLElement {
  const card = document.createElement("article");
  card.className = "card approval-card";
  card.dataset.testid = "approval-card";
  card.dataset.invocationId = approval.invocation_id;
  const tool = document.createElement("div");
  tool.dataset.testid = "approval-tool";
  tool.textContent = approval.tool;
  const args = document.createElement("div");
  args.dataset.testid = "approval-args";
  args.textContent = summarizeArgs(approval.arguments);
  const impact = document.createElement("div");
  impact.dataset.testid = "approval-impact";
  impact.textContent = impactNote(approval.tool);
  const approve = document.createElement("button");
  approve.type = "button";
  approve.dataset.testid = "approval-approve";
  approve.dataset.invocationId = approval.invocation_id;
  approve.textContent = strings.approve;
  approve.disabled = session.view.resolving[approval.invocation_id] === true;
  const reject = document.createElement("button");
  reject.type = "button";
  reject.dataset.testid = "approval-reject";
  reject.dataset.invocationId = approval.invocation_id;
  reject.textContent = strings.reject;
  reject.disabled = session.view.resolving[approval.invocation_id] === true;
  card.append(tool, args, impact, approve, reject);
  return card;
}

function renderQueue(session: ChatSession, queueDrafts: Map<string, string>): HTMLElement {
  const bar = document.createElement("div");
  bar.className = "queue-bar";
  bar.dataset.testid = "queue-bar";
  if (session.view.queue.length === 0) {
    bar.hidden = true;
    return bar;
  }
  for (const item of session.view.queue) {
    const row = document.createElement("div");
    row.className = "queue-item";
    row.dataset.testid = "queue-item";
    const input = document.createElement("input");
    input.dataset.testid = "queue-edit";
    input.dataset.queueEdit = "1";
    input.dataset.queueId = item.queue_id;
    input.value = queueDrafts.get(item.queue_id) ?? item.text;
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.dataset.testid = "queue-cancel";
    cancel.dataset.queueId = item.queue_id;
    cancel.textContent = strings.queueCancel;
    row.append(input, cancel);
    bar.append(row);
  }
  return bar;
}

function renderTodos(session: ChatSession): HTMLElement {
  const panel = document.createElement("aside");
  panel.className = "todos";
  panel.dataset.testid = "todo-panel";
  const heading = document.createElement("div");
  heading.className = "todos-title";
  heading.textContent = strings.todos;
  panel.append(heading);
  for (const item of session.view.todos) {
    const row = document.createElement("div");
    row.className = "todo-item";
    row.dataset.testid = "todo-item";
    row.dataset.todoId = item.id;
    const title = document.createElement("span");
    title.textContent = item.title;
    const done = document.createElement("button");
    done.type = "button";
    done.dataset.testid = "todo-complete";
    done.dataset.todoId = item.id;
    done.textContent = strings.todoDone;
    row.append(title, done);
    panel.append(row);
  }
  return panel;
}

function renderComposer(session: ChatSession, composerText: string): HTMLElement {
  const wrap = document.createElement("footer");
  wrap.className = "composer-wrap";
  if (session.view.sendError !== null) {
    const error = document.createElement("div");
    error.className = "send-error";
    error.dataset.testid = "composer-retry";
    error.textContent = `${strings.sendFailed} `;
    const retry = document.createElement("button");
    retry.type = "button";
    retry.textContent = strings.retry;
    retry.dataset.action = "retry";
    error.append(retry);
    wrap.append(error);
  }
  const bar = document.createElement("div");
  bar.className = "composer";
  const input = document.createElement("textarea");
  input.dataset.testid = "composer-input";
  input.placeholder = strings.composerPlaceholder;
  input.rows = 1;
  input.value = composerText;
  input.disabled = session.view.connection !== "connected";
  const streaming = session.view.draft !== null || session.view.busy;
  const button = document.createElement("button");
  button.type = "button";
  if (streaming) {
    button.dataset.testid = "composer-stop";
    button.textContent = strings.stop;
  } else {
    button.dataset.testid = "composer-send";
    button.textContent = strings.send;
    button.disabled =
      session.view.connection !== "connected" || session.view.busy || session.view.sendError !== null;
  }
  bar.append(input, button);
  if (streaming) {
    const queue = document.createElement("button");
    queue.type = "button";
    queue.dataset.testid = "composer-queue";
    queue.textContent = strings.queueSend;
    const interrupt = document.createElement("button");
    interrupt.type = "button";
    interrupt.dataset.testid = "composer-interrupt";
    interrupt.textContent = strings.interruptSend;
    bar.append(queue, interrupt);
  }
  wrap.append(bar);
  return wrap;
}

function bind(
  root: HTMLElement,
  session: ChatSession,
  onInput: (value: string) => void,
  onSent: () => void,
  isRendering: () => boolean,
  onRenameDraft: (value: string) => void,
  onQueueDraft: (queueId: string, value: string) => void,
): void {
  const input = root.querySelector("[data-testid=composer-input]");
  const send = root.querySelector("[data-testid=composer-send]");
  const stop = root.querySelector("[data-testid=composer-stop]");
  const queue = root.querySelector("[data-testid=composer-queue]");
  const interrupt = root.querySelector("[data-testid=composer-interrupt]");
  const clear = root.querySelector("[data-testid=history-clear]");
  const retry = root.querySelector("[data-action=retry]");
  const resendButtons = root.querySelectorAll("[data-testid=message-resend]");
  const create = root.querySelector("[data-testid=session-create]");
  if (input instanceof HTMLTextAreaElement) {
    input.addEventListener("input", () => {
      onInput(input.value);
      session.clearSendError();
    });
    input.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" || event.shiftKey) {
        return;
      }
      if (event.isComposing || event.keyCode === 229) {
        return;
      }
      event.preventDefault();
      const action = session.view.busy ? session.queueSend(input.value) : session.send(input.value);
      void action.then((submitted) => {
        if (submitted) {
          onSent();
        }
      });
    });
  }
  if (send instanceof HTMLButtonElement && input instanceof HTMLTextAreaElement) {
    send.addEventListener("click", () => {
      void session.send(input.value).then((submitted) => {
        if (submitted) {
          onSent();
        }
      });
    });
  }
  if (stop instanceof HTMLButtonElement) {
    stop.addEventListener("click", () => {
      void session.stopReply();
    });
  }
  if (queue instanceof HTMLButtonElement && input instanceof HTMLTextAreaElement) {
    queue.addEventListener("click", () => {
      void session.queueSend(input.value).then((submitted) => {
        if (submitted) {
          onSent();
        }
      });
    });
  }
  if (interrupt instanceof HTMLButtonElement && input instanceof HTMLTextAreaElement) {
    interrupt.addEventListener("click", () => {
      void session.interruptSend(input.value).then((submitted) => {
        if (submitted) {
          onSent();
        }
      });
    });
  }
  if (clear instanceof HTMLButtonElement) {
    clear.addEventListener("click", () => {
      void session.clearHistory();
    });
  }
  if (retry instanceof HTMLButtonElement) {
    retry.addEventListener("click", () => {
      void session.retrySend().then((submitted) => {
        if (submitted) {
          onSent();
        }
      });
    });
  }
  if (create instanceof HTMLButtonElement) {
    create.addEventListener("click", () => {
      void session.createSession();
    });
  }
  for (const resend of resendButtons) {
    if (!(resend instanceof HTMLButtonElement)) {
      continue;
    }
    resend.addEventListener("click", () => {
      const text = resend.dataset.resendText;
      if (text !== undefined) {
        void session.resendUnknown(text);
      }
    });
  }
  for (const button of root.querySelectorAll("[data-testid=session-switch]")) {
    if (!(button instanceof HTMLButtonElement)) {
      continue;
    }
    button.addEventListener("click", () => {
      const sessionId = button.dataset.sessionId;
      if (sessionId !== undefined) {
        void session.switchSession(sessionId);
      }
    });
  }
  for (const button of root.querySelectorAll("[data-testid=session-rename]")) {
    if (!(button instanceof HTMLButtonElement)) {
      continue;
    }
    button.addEventListener("click", () => {
      const sessionId = button.dataset.sessionId;
      if (sessionId !== undefined) {
        session.beginRename(sessionId);
      }
    });
  }
  const renameInput = root.querySelector("[data-testid=session-rename-input]");
  if (renameInput instanceof HTMLInputElement) {
    renameInput.addEventListener("input", () => {
      onRenameDraft(renameInput.value);
    });
    renameInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        const target = session.view.renameTarget;
        if (target !== null) {
          void session.renameSession(target, renameInput.value);
        }
      }
      if (event.key === "Escape") {
        session.cancelRename();
      }
    });
    renameInput.addEventListener("blur", () => {
      if (isRendering()) {
        return;
      }
      const target = session.view.renameTarget;
      if (target !== null) {
        void session.renameSession(target, renameInput.value);
      }
    });
  }
  for (const button of root.querySelectorAll("[data-testid=session-delete]")) {
    if (!(button instanceof HTMLButtonElement)) {
      continue;
    }
    button.addEventListener("click", () => {
      const sessionId = button.dataset.sessionId;
      if (sessionId !== undefined) {
        session.askDelete(sessionId);
      }
    });
  }
  const confirm = root.querySelector("[data-testid=session-delete-yes]");
  const cancelDelete = root.querySelector("[data-testid=session-delete-no]");
  if (confirm instanceof HTMLButtonElement) {
    confirm.addEventListener("click", () => {
      void session.confirmDelete();
    });
  }
  if (cancelDelete instanceof HTMLButtonElement) {
    cancelDelete.addEventListener("click", () => {
      session.cancelDelete();
    });
  }
  for (const button of root.querySelectorAll("[data-testid=approval-approve]")) {
    if (!(button instanceof HTMLButtonElement)) {
      continue;
    }
    button.addEventListener("click", () => {
      const invocationId = button.dataset.invocationId;
      if (invocationId !== undefined) {
        void session.resolveApproval(invocationId, "approve");
      }
    });
  }
  for (const button of root.querySelectorAll("[data-testid=approval-reject]")) {
    if (!(button instanceof HTMLButtonElement)) {
      continue;
    }
    button.addEventListener("click", () => {
      const invocationId = button.dataset.invocationId;
      if (invocationId !== undefined) {
        void session.resolveApproval(invocationId, "deny");
      }
    });
  }
  for (const button of root.querySelectorAll("[data-testid=note-undo]")) {
    if (!(button instanceof HTMLButtonElement)) {
      continue;
    }
    button.addEventListener("click", () => {
      const writeId = button.dataset.writeId;
      if (writeId !== undefined) {
        void session.undoNote(writeId);
      }
    });
  }
  for (const button of root.querySelectorAll("[data-testid=tool-row-toggle]")) {
    if (!(button instanceof HTMLButtonElement)) {
      continue;
    }
    button.addEventListener("click", () => {
      const invocationId = button.dataset.invocationId;
      if (invocationId !== undefined) {
        session.toggleTool(invocationId);
      }
    });
  }
  for (const field of root.querySelectorAll("[data-testid=queue-edit]")) {
    if (!(field instanceof HTMLInputElement)) {
      continue;
    }
    field.addEventListener("input", () => {
      const queueId = field.dataset.queueId;
      if (queueId !== undefined) {
        onQueueDraft(queueId, field.value);
      }
    });
    field.addEventListener("keydown", (event) => {
      if (event.key !== "Enter") {
        return;
      }
      const queueId = field.dataset.queueId;
      if (queueId !== undefined) {
        void session.editQueueItem(queueId, field.value);
      }
    });
    field.addEventListener("change", () => {
      if (isRendering()) {
        return;
      }
      const queueId = field.dataset.queueId;
      if (queueId !== undefined) {
        void session.editQueueItem(queueId, field.value);
      }
    });
  }
  for (const button of root.querySelectorAll("[data-testid=queue-cancel]")) {
    if (!(button instanceof HTMLButtonElement)) {
      continue;
    }
    button.addEventListener("click", () => {
      const queueId = button.dataset.queueId;
      if (queueId !== undefined) {
        void session.cancelQueueItem(queueId);
      }
    });
  }
  for (const button of root.querySelectorAll("[data-testid=todo-complete]")) {
    if (!(button instanceof HTMLButtonElement)) {
      continue;
    }
    button.addEventListener("click", () => {
      const todoId = button.dataset.todoId;
      if (todoId !== undefined) {
        void session.completeTodo(todoId);
      }
    });
  }
}

function lastUserText(messages: Message[], index: number): string | null {
  for (let cursor = index - 1; cursor >= 0; cursor -= 1) {
    const message = messages[cursor];
    if (message !== undefined && message.role === "user") {
      return message.text;
    }
  }
  return null;
}

function connectionLabel(status: ChatSession["view"]["connection"]): string {
  if (status === "connected") {
    return strings.connected;
  }
  if (status === "connecting") {
    return strings.connecting;
  }
  return strings.disconnected;
}

function textNode(text: string): HTMLElement {
  const body = document.createElement("div");
  body.className = "body";
  body.textContent = text;
  return body;
}

function formatNow(): string {
  return new Intl.DateTimeFormat("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date());
}

function badgeLabel(status: string, unread: boolean): string {
  if (status === "running") {
    return strings.badgeRunning;
  }
  if (status === "pending_approval") {
    return strings.badgeApproval;
  }
  if (unread) {
    return strings.badgeUnread;
  }
  return "";
}

function summarizeArgs(args: Record<string, unknown>): string {
  return JSON.stringify(args);
}

function impactNote(tool: string): string {
  if (tool.includes("delete")) {
    return "批准后将删除对应数据。";
  }
  if (tool.includes("update") || tool.includes("write")) {
    return "批准后将改写已有内容。";
  }
  return "批准后将执行该工具并继续本轮对话。";
}

function cssEscape(value: string): string {
  if (typeof CSS !== "undefined" && typeof CSS.escape === "function") {
    return CSS.escape(value);
  }
  return value.replace(/"/g, "");
}
