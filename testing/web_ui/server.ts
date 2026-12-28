import { spawn, type ChildProcess } from "node:child_process";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";

export const TOKEN = "local-dev-token";
const REPO_ROOT = join(import.meta.dirname, "..", "..");

export interface StartedServer {
  proc: ChildProcess;
  httpUrl: string;
  wsUrl: string;
  launchUrl: string;
  dbPath: string;
  dataDir: string;
}

export async function startFakeRuntime(options: {
  script: string;
  replyText?: string;
  slowDelayS?: number;
}): Promise<StartedServer> {
  const dir = mkdtempSync(join(tmpdir(), "mybot-ui-"));
  const dbPath = join(dir, "control.sqlite");
  const staticDir = join(REPO_ROOT, "tmp", "web-ui");
  const args = [
    "run",
    "python",
    "-m",
    "runtime",
    "--db",
    dbPath,
    "--token",
    TOKEN,
    "--harness",
    "fake",
    "--script",
    options.script,
    "--reply-text",
    options.replyText ?? "hello from fake",
    "--static-dir",
    staticDir,
  ];
  if (options.slowDelayS !== undefined) {
    args.push("--slow-delay", String(options.slowDelayS));
  }
  return spawnRuntime(args, dbPath);
}

export async function startDshRuntime(options: {
  replies?: unknown[];
  testTools?: boolean;
}): Promise<StartedServer & { stopMock: () => void }> {
  const dir = mkdtempSync(join(tmpdir(), "mybot-ui-dsh-"));
  const dbPath = join(dir, "control.sqlite");
  const repliesPath = join(dir, "replies.json");
  writeFileSync(repliesPath, JSON.stringify(options.replies ?? []), "utf-8");
  const mock = spawn(
    "uv",
    ["run", "python", join(REPO_ROOT, "testing", "web_ui", "dsh_mock.py"), repliesPath],
    {
      cwd: REPO_ROOT,
      env: pythonEnv(),
      stdio: ["ignore", "pipe", "pipe"],
    },
  );
  const mockUrl = await waitForLine(mock, "MOCK ");
  const staticDir = join(REPO_ROOT, "tmp", "web-ui");
  const args = [
    "run",
    "python",
    "-m",
    "runtime",
    "--db",
    dbPath,
    "--token",
    TOKEN,
    "--harness",
    "dsh",
    "--dsh-home",
    join(dir, "dsh-home"),
    "--workspace",
    join(dir, "workspace"),
    "--llm-base-url",
    mockUrl,
    "--static-dir",
    staticDir,
  ];
  if (options.testTools === true) {
    args.push("--test-tools");
  }
  const started = await spawnRuntime(args, dbPath);
  return {
    ...started,
    stopMock: () => {
      mock.kill("SIGTERM");
    },
  };
}

export async function listMessages(wsUrl: string): Promise<unknown[]> {
  const { spawnSync } = await import("node:child_process");
  const completed = spawnSync("uv", ["run", "python", join(REPO_ROOT, "testing", "web_ui", "list_messages.py"), wsUrl], {
    cwd: REPO_ROOT,
    env: { ...pythonEnv(), MYBOT_UI_TOKEN: TOKEN },
    encoding: "utf-8",
  });
  if (completed.status !== 0) {
    throw new Error(completed.stderr || "message.list helper failed");
  }
  const parsed: unknown = JSON.parse(completed.stdout);
  if (!Array.isArray(parsed)) {
    throw new Error("message.list helper returned a non-array");
  }
  return parsed;
}

export async function seedTodos(dataDir: string, items: unknown[]): Promise<unknown[]> {
  const { spawnSync } = await import("node:child_process");
  const completed = spawnSync(
    "uv",
    ["run", "python", join(REPO_ROOT, "testing", "web_ui", "seed_todos.py"), dataDir, JSON.stringify(items)],
    {
      cwd: REPO_ROOT,
      env: pythonEnv(),
      encoding: "utf-8",
    },
  );
  if (completed.status !== 0) {
    throw new Error(completed.stderr || "todo seed helper failed");
  }
  const parsed: unknown = JSON.parse(completed.stdout);
  if (!Array.isArray(parsed)) {
    throw new Error("todo seed helper returned a non-array");
  }
  return parsed;
}

async function spawnRuntime(args: string[], dbPath: string): Promise<StartedServer> {
  const proc = spawn("uv", args, {
    cwd: REPO_ROOT,
    env: pythonEnv(),
    stdio: ["ignore", "pipe", "pipe"],
  });
  const wsUrl = await waitForLine(proc, "READY ");
  const port = wsUrl.split(":").at(-1);
  if (port === undefined) {
    throw new Error("runtime READY line missing port");
  }
  const httpUrl = `http://127.0.0.1:${port}`;
  await waitForHealth(httpUrl);
  const launchUrl = `${httpUrl}/?token=${encodeURIComponent(TOKEN)}&ws=${encodeURIComponent(wsUrl)}`;
  return { proc, httpUrl, wsUrl, launchUrl, dbPath, dataDir: dirname(dbPath) };
}

function pythonEnv(): NodeJS.ProcessEnv {
  const pythonPath = [REPO_ROOT, join(REPO_ROOT, "components")].join(":");
  return {
    ...process.env,
    PYTHONPATH: process.env.PYTHONPATH ? `${pythonPath}:${process.env.PYTHONPATH}` : pythonPath,
  };
}

function waitForLine(proc: ChildProcess, prefix: string): Promise<string> {
  return new Promise((resolve, reject) => {
    const stdout = proc.stdout;
    if (stdout === null) {
      reject(new Error("missing stdout"));
      return;
    }
    let buffer = "";
    const timer = setTimeout(() => {
      reject(new Error(`timeout waiting for ${prefix}`));
    }, 30_000);
    stdout.on("data", (chunk: Buffer | string) => {
      buffer += chunk.toString();
      const lines = buffer.split("\n");
      for (const line of lines) {
        if (line.startsWith(prefix)) {
          clearTimeout(timer);
          resolve(line.slice(prefix.length).trim());
        }
      }
    });
    proc.on("exit", (code) => {
      clearTimeout(timer);
      reject(new Error(`process exited before ${prefix}: ${code}`));
    });
  });
}

async function waitForHealth(httpUrl: string): Promise<void> {
  const deadline = Date.now() + 15_000;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`${httpUrl}/health`);
      if (response.ok) {
        return;
      }
    } catch {
    }
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  throw new Error("health check timed out");
}

export function stopServer(server: StartedServer): void {
  if (server.proc.exitCode === null) {
    server.proc.kill("SIGTERM");
  }
}
