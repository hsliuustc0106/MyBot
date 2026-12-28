import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "@playwright/test";
import { startDshRuntime, stopServer } from "./server";

const CREATE_TOOL = "mcp__host__notes_create";

test("note create undo and conflict hint", async ({ page }) => {
  const server = await startDshRuntime({
    replies: [
      {
        script: "tool_call",
        calls: [{ id: "call_create", name: CREATE_TOOL, input: { path: "today.md", content: "hello note" } }],
      },
      "笔记已写好",
    ],
  });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("写一条笔记");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("note-card")).toBeVisible();
    await expect(page.getByTestId("note-path")).toContainText("today.md");
    await expect(page.getByTestId("note-summary")).toContainText("hello note");
    await page.getByTestId("note-undo").click();
    await expect(page.getByTestId("note-state")).toHaveText("已撤回");
  } finally {
    stopServer(server);
    server.stopMock();
  }
});

test("note undo conflict after external edit", async ({ page }) => {
  const server = await startDshRuntime({
    replies: [
      {
        script: "tool_call",
        calls: [{ id: "call_create", name: CREATE_TOOL, input: { path: "conflict.md", content: "original" } }],
      },
      "笔记已写好",
    ],
  });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("写冲突笔记");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("note-card")).toBeVisible();
    writeFileSync(join(server.dataDir, "notes", "conflict.md"), "changed outside", "utf-8");
    await page.getByTestId("note-undo").click();
    await expect(page.getByTestId("note-undo-error")).toContainText("外部修改");
  } finally {
    stopServer(server);
    server.stopMock();
  }
});
