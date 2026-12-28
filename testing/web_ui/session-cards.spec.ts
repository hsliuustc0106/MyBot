import { expect, test } from "@playwright/test";
import { startDshRuntime, stopServer } from "./server";

test("note and tool cards survive session switch and reload", async ({ page }) => {
  const server = await startDshRuntime({
    replies: [
      {
        script: "tool_call",
        calls: [
          {
            id: "call_create",
            name: "mcp__host__notes_create",
            input: { path: "keep.md", content: "keep note" },
          },
        ],
      },
      "卡片应保留",
    ],
  });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("写笔记并跑工具");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("note-card")).toBeVisible();
    await expect(page.getByTestId("tool-row")).toBeVisible();
    await expect(page.getByTestId("note-undo")).toBeVisible();
    await page.getByTestId("session-create").click();
    await expect(page.getByTestId("session-item")).toHaveCount(2);
    await expect(page.getByTestId("note-card")).toHaveCount(0);
    await expect(page.getByTestId("tool-row")).toHaveCount(0);
    await page.getByTestId("session-item").nth(0).getByTestId("session-switch").click();
    await expect(page.getByTestId("note-card")).toBeVisible();
    await expect(page.getByTestId("tool-row")).toBeVisible();
    await expect(page.getByTestId("note-undo")).toBeVisible();
    await page.reload();
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await expect(page.getByTestId("note-card")).toBeVisible();
    await expect(page.getByTestId("tool-row")).toBeVisible();
    await expect(page.getByTestId("note-undo")).toBeVisible();
    await page.getByTestId("note-undo").click();
    await expect(page.getByTestId("note-state")).toHaveText("已撤回");
  } finally {
    stopServer(server);
    server.stopMock();
  }
});
