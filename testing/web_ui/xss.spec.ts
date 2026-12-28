import { spawn, type ChildProcess } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "@playwright/test";
import { startDshRuntime, startFakeRuntime, stopServer } from "./server";

const PAYLOAD = '<img src=x onerror="window.__xss=1"><script>window.__xss=1</script>';
const REPO_ROOT = join(import.meta.dirname, "..", "..");

test("model text is escaped and does not execute", async ({ page }) => {
  const server = await startFakeRuntime({ script: "reply", replyText: PAYLOAD });
  try {
    await page.addInitScript(() => {
      (window as Window & { __xss?: number }).__xss = 0;
    });
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill(PAYLOAD);
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("message-user-0")).toContainText("<img src=x");
    await expect(page.getByTestId("chat-thread")).toContainText("<script>window.__xss=1</script>");
    await expect(page.locator("[data-testid=chat-thread] img")).toHaveCount(0);
    await expect(page.locator("[data-testid=chat-thread] script")).toHaveCount(0);
    const flagged = await page.evaluate(() => (window as Window & { __xss?: number }).__xss ?? 0);
    expect(flagged).toBe(0);
  } finally {
    stopServer(server);
  }
});

test("note summary pdf and web tool results stay escaped", async ({ page }) => {
  await page.addInitScript(() => {
    (window as Window & { __xss?: number }).__xss = 0;
  });
  const noteServer = await startDshRuntime({
    replies: [
      {
        script: "tool_call",
        calls: [
          {
            id: "call_create",
            name: "mcp__host__notes_create",
            input: { path: "xss.md", content: PAYLOAD },
          },
        ],
      },
      "笔记已写好",
    ],
  });
  try {
    await page.goto(noteServer.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("写危险笔记");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("note-card")).toBeVisible();
    await expect(page.getByTestId("note-summary")).toContainText("<img src=x");
    await expect(page.getByTestId("note-summary")).toContainText("<script>window.__xss=1</script>");
    await expect(page.locator("[data-testid=note-card] img")).toHaveCount(0);
    await expect(page.locator("[data-testid=note-card] script")).toHaveCount(0);
  } finally {
    stopServer(noteServer);
    noteServer.stopMock();
  }

  const pdfServer = await startDshRuntime({
    replies: [
      {
        script: "tool_call",
        calls: [
          {
            id: "call_pdf",
            name: "mcp__host__doc_read_pages",
            input: { path: "xss.pdf", start: 1, end: 1 },
          },
        ],
      },
      "文档已读完",
    ],
  });
  try {
    mkdirSync(join(pdfServer.dataDir, "docs"), { recursive: true });
    writePdf(join(pdfServer.dataDir, "docs", "xss.pdf"), "XSSPDF");
    writeFileSync(join(pdfServer.dataDir, "docs", "xss.txt"), PAYLOAD, "utf-8");
    await page.goto(pdfServer.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("读 PDF");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("tool-row")).toBeVisible();
    await page.getByTestId("tool-row-toggle").click();
    await expect(page.getByTestId("tool-row-detail")).toContainText("XSSPDF");
    await expect(page.locator("[data-testid=tool-row-detail] img")).toHaveCount(0);
    await expect(page.locator("[data-testid=tool-row-detail] script")).toHaveCount(0);
  } finally {
    stopServer(pdfServer);
    pdfServer.stopMock();
  }

  const txtServer = await startDshRuntime({
    replies: [
      {
        script: "tool_call",
        calls: [
          {
            id: "call_txt",
            name: "mcp__host__doc_read_pages",
            input: { path: "xss.txt", start: 1, end: 1 },
          },
        ],
      },
      "文本已读完",
    ],
  });
  try {
    mkdirSync(join(txtServer.dataDir, "docs"), { recursive: true });
    writeFileSync(join(txtServer.dataDir, "docs", "xss.txt"), PAYLOAD, "utf-8");
    await page.goto(txtServer.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("读文本");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("tool-row")).toBeVisible();
    await page.getByTestId("tool-row-toggle").click();
    await expect(page.getByTestId("tool-row-detail")).toContainText("<script>window.__xss=1</script>");
    await expect(page.locator("[data-testid=chat-thread] img")).toHaveCount(0);
    await expect(page.locator("[data-testid=chat-thread] script")).toHaveCount(0);
  } finally {
    stopServer(txtServer);
    txtServer.stopMock();
  }

  const keenable = await startKeenableMock(PAYLOAD);
  process.env.MYBOT_KEENABLE_BASE_URL = keenable.url;
  const webServer = await startDshRuntime({
    replies: [
      {
        script: "tool_call",
        calls: [
          {
            id: "call_web",
            name: "mcp__host__web_fetch",
            input: { url: "https://1.1.1.1/xss" },
          },
        ],
      },
      "网页已抓取",
    ],
  });
  try {
    await page.goto(webServer.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("抓网页");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("tool-row")).toBeVisible();
    await page.getByTestId("tool-row-toggle").click();
    await expect(page.getByTestId("tool-row-detail")).toContainText("<script>window.__xss=1</script>");
    await expect(page.locator("[data-testid=chat-thread] img")).toHaveCount(0);
    await expect(page.locator("[data-testid=chat-thread] script")).toHaveCount(0);
    const flagged = await page.evaluate(() => (window as Window & { __xss?: number }).__xss ?? 0);
    expect(flagged).toBe(0);
  } finally {
    stopServer(webServer);
    webServer.stopMock();
    keenable.proc.kill("SIGTERM");
    delete process.env.MYBOT_KEENABLE_BASE_URL;
  }
});

function writePdf(path: string, text: string): void {
  const content = `BT /F1 12 Tf 10 100 Td (${text}) Tj ET\n`;
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
    `<< /Length ${content.length} >>\nstream\n${content}endstream`,
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
  ];
  const pieces = ["%PDF-1.1\n"];
  const offsets = [0];
  let position = pieces[0]?.length ?? 0;
  objects.forEach((body, index) => {
    offsets.push(position);
    const chunk = `${index + 1} 0 obj\n${body}\nendobj\n`;
    pieces.push(chunk);
    position += chunk.length;
  });
  const xref = ["xref\n", `0 ${objects.length + 1}\n`, "0000000000 65535 f \n"];
  for (const offset of offsets.slice(1)) {
    xref.push(`${offset.toString().padStart(10, "0")} 00000 n \n`);
  }
  const trailer = `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${position}\n%%EOF\n`;
  writeFileSync(path, `${pieces.join("")}${xref.join("")}${trailer}`, "latin1");
}

async function startKeenableMock(content: string): Promise<{ proc: ChildProcess; url: string }> {
  const payloadPath = join(REPO_ROOT, "tmp", `keenable-${Date.now()}.json`);
  mkdirSync(join(REPO_ROOT, "tmp"), { recursive: true });
  writeFileSync(payloadPath, JSON.stringify({ content }), "utf-8");
  const proc = spawn(
    "uv",
    ["run", "python", join(REPO_ROOT, "testing", "web_ui", "keenable_mock.py"), payloadPath],
    {
      cwd: REPO_ROOT,
      env: process.env,
      stdio: ["ignore", "pipe", "pipe"],
    },
  );
  const url = await waitForLine(proc, "KEENABLE ");
  return { proc, url };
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
    }, 15_000);
    stdout.on("data", (chunk: Buffer | string) => {
      buffer += chunk.toString();
      for (const line of buffer.split("\n")) {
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
