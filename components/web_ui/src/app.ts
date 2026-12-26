import type { Message } from "../../../contracts/generated/ts/chat_c1";
import { ChatSession } from "./session";
import { strings } from "./strings";

export function mountApp(root: HTMLElement, session: ChatSession, setRender: (render: () => void) => void): void {
  let composerText = "";
  const render = (): void => {
    const active = document.activeElement;
    const keepFocus = active instanceof HTMLTextAreaElement && active.dataset.testid === "composer-input";
    const selectionStart = keepFocus ? active.selectionStart : null;
    const selectionEnd = keepFocus ? active.selectionEnd : null;
    root.replaceChildren(renderShell(session, composerText));
    bind(root, session, (value) => {
      composerText = value;
    }, () => {
      composerText = "";
    });
    const thread = root.querySelector("[data-testid=chat-thread]");
    if (thread instanceof HTMLElement) {
      thread.scrollTop = thread.scrollHeight;
    }
    const input = root.querySelector("[data-testid=composer-input]");
    if (keepFocus && input instanceof HTMLTextAreaElement) {
      input.focus();
      if (selectionStart !== null && selectionEnd !== null) {
        input.setSelectionRange(selectionStart, selectionEnd);
      }
    }
  };
  setRender(render);
  session.start();
  window.addEventListener("beforeunload", () => {
    session.stop();
  });
  render();
}

function renderShell(session: ChatSession, composerText: string): HTMLElement {
  const shell = document.createElement("div");
  shell.className = "shell";
  shell.append(renderTopBar(session), renderThread(session), renderComposer(session, composerText));
  return shell;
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

function renderThread(session: ChatSession): HTMLElement {
  const thread = document.createElement("main");
  thread.className = "thread";
  thread.dataset.testid = "chat-thread";
  const items = session.view.messages;
  if (items.length > 0 || session.view.draft !== null) {
    const separator = document.createElement("div");
    separator.className = "time-separator";
    separator.dataset.testid = "time-separator";
    separator.textContent = formatNow();
    thread.append(separator);
  }
  items.forEach((message, index) => {
    thread.append(renderMessage(session, message, index, lastUserText(items, index)));
  });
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
  state.className = "state";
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
  wrap.append(bar);
  return wrap;
}

function bind(
  root: HTMLElement,
  session: ChatSession,
  onInput: (value: string) => void,
  onSent: () => void,
): void {
  const input = root.querySelector("[data-testid=composer-input]");
  const send = root.querySelector("[data-testid=composer-send]");
  const stop = root.querySelector("[data-testid=composer-stop]");
  const clear = root.querySelector("[data-testid=history-clear]");
  const retry = root.querySelector("[data-action=retry]");
  const resendButtons = root.querySelectorAll("[data-testid=message-resend]");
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
      void session.send(input.value).then((submitted) => {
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
