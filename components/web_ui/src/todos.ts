export interface TodoItemView {
  id: string;
  title: string;
  notes: string;
  status: "open" | "done";
  due_at: string | null;
  priority: string;
}

export class TodoClient {
  constructor(
    private readonly httpBase: string,
    private readonly token: string,
  ) {}

  async listOpen(): Promise<TodoItemView[]> {
    return this.getItems("/todos?status=open");
  }

  async listDue(): Promise<TodoItemView[]> {
    return this.getItems("/todos/due");
  }

  async markDone(todoId: string): Promise<void> {
    const response = await fetch(`${this.httpBase}/todos/${encodeURIComponent(todoId)}/done`, {
      method: "POST",
      headers: { Authorization: `Bearer ${this.token}` },
    });
    if (!response.ok) {
      throw new Error("todo complete failed");
    }
  }

  private async getItems(path: string): Promise<TodoItemView[]> {
    const response = await fetch(`${this.httpBase}${path}`, {
      headers: { Authorization: `Bearer ${this.token}` },
    });
    if (!response.ok) {
      throw new Error("todo query failed");
    }
    const loaded: unknown = await response.json();
    if (!isRecord(loaded) || !Array.isArray(loaded.items)) {
      throw new Error("invalid todo payload");
    }
    return loaded.items.map(asTodo);
  }
}

export function httpBaseFromWs(wsUrl: string): string {
  if (wsUrl.startsWith("wss://")) {
    return `https://${wsUrl.slice("wss://".length)}`;
  }
  if (wsUrl.startsWith("ws://")) {
    return `http://${wsUrl.slice("ws://".length)}`;
  }
  return wsUrl;
}

function asTodo(value: unknown): TodoItemView {
  if (!isRecord(value) || typeof value.id !== "string" || typeof value.title !== "string") {
    throw new Error("invalid todo item");
  }
  const status = value.status === "done" ? "done" : "open";
  const due = value.due_at === null || typeof value.due_at === "string" ? value.due_at : null;
  return {
    id: value.id,
    title: value.title,
    notes: typeof value.notes === "string" ? value.notes : "",
    status,
    due_at: due,
    priority: typeof value.priority === "string" ? value.priority : "normal",
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}
