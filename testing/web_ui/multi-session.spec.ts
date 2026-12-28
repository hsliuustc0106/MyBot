import { expect, test } from "@playwright/test";
import { startDshRuntime, startFakeRuntime, stopServer } from "./server";

test("multi-session switching keeps the other run alive", async ({ page }) => {
  const server = await startFakeRuntime({
    script: "slow_reply",
    replyText: "会话甲仍在输出直到完成。",
    slowDelayS: 0.6,
  });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await expect(page.getByTestId("session-item")).toHaveCount(1);
    await page.getByTestId("session-create").click();
    await expect(page.getByTestId("session-item")).toHaveCount(2);
    const first = page.getByTestId("session-item").nth(0);
    const second = page.getByTestId("session-item").nth(1);
    await first.getByTestId("session-switch").click();
    await page.getByTestId("composer-input").fill("甲会话慢慢说");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("composer-stop")).toBeVisible();
    await second.getByTestId("session-switch").click();
    await expect(first.getByTestId("session-badge")).toHaveText("运行中");
    await page.getByTestId("composer-input").fill("乙会话你好");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("chat-thread")).toContainText("乙会话你好");
    await expect(first.getByTestId("session-badge")).toHaveText("未读");
    await first.getByTestId("session-switch").click();
    await expect(page.getByTestId("chat-thread")).toContainText("甲会话慢慢说");
    await expect(page.getByTestId("message-state").first()).toHaveText(/流式中|已完成/);
    await expect(page.getByTestId("composer-send")).toBeVisible();
    await expect(page.getByTestId("chat-thread")).toContainText("会话甲仍在输出直到完成。");
    await expect(page.getByTestId("message-state").last()).toHaveText("已完成");
    await first.getByTestId("session-rename").click();
    await page.getByTestId("session-rename-input").fill("晨间");
    await page.getByTestId("session-rename-input").press("Enter");
    await expect(first.getByTestId("session-switch")).toHaveText("晨间");
    await second.getByTestId("session-switch").click();
    await expect(page.getByTestId("composer-send")).toBeVisible();
    await second.getByTestId("session-delete").click();
    await expect(page.getByTestId("session-delete-confirm")).toBeVisible();
    await page.getByTestId("session-delete-yes").click();
    await expect(page.getByTestId("session-item")).toHaveCount(1);
  } finally {
    stopServer(server);
  }
});

test("pending approval badge stays visible after switching away", async ({ page }) => {
  const server = await startDshRuntime({
    testTools: true,
    replies: [
      {
        script: "tool_call",
        calls: [{ id: "call_appr", name: "mcp__host__needs_approval", input: { note: "徽标审批" } }],
      },
      "等待审批",
    ],
  });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("session-create").click();
    await expect(page.getByTestId("session-item")).toHaveCount(2);
    const first = page.getByTestId("session-item").nth(0);
    const second = page.getByTestId("session-item").nth(1);
    await first.getByTestId("session-switch").click();
    await page.getByTestId("composer-input").fill("请审批");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("approval-card")).toBeVisible();
    await second.getByTestId("session-switch").click();
    await expect(first.getByTestId("session-badge")).toHaveText("待审批");
  } finally {
    stopServer(server);
    server.stopMock();
  }
});
