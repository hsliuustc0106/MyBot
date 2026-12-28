import { expect, test } from "@playwright/test";
import { seedTodos, startDshRuntime, startFakeRuntime, stopServer } from "./server";

test("refresh restores sessions run approvals and todos", async ({ page }) => {
  const fake = await startFakeRuntime({ script: "stall", replyText: "不该出现" });
  try {
    await seedTodos(fake.dataDir, [{ title: "刷新后仍在", due_at: "overdue" }]);
    await page.goto(fake.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("session-create").click();
    await expect(page.getByTestId("session-item")).toHaveCount(2);
    const first = page.getByTestId("session-item").nth(0);
    await first.getByTestId("session-switch").click();
    await page.getByTestId("composer-input").fill("刷新前开跑");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("composer-stop")).toBeVisible();
    await expect(first).toHaveClass(/active/);
    await expect(first.getByTestId("session-badge")).toHaveText("运行中");
    await page.reload();
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await expect(page.getByTestId("session-item")).toHaveCount(2);
    await expect(page.getByTestId("session-item").nth(0)).toHaveClass(/active/);
    await expect(page.getByTestId("session-item").nth(0).getByTestId("session-badge")).toHaveText("运行中");
    await expect(page.getByTestId("session-item").nth(1).getByTestId("session-badge")).toHaveText("");
    await expect(page.getByTestId("composer-stop")).toBeVisible();
    await expect(page.getByTestId("todo-item")).toContainText("刷新后仍在");
    await expect(page.getByTestId("todo-due-banner")).toContainText("刷新后仍在");
  } finally {
    stopServer(fake);
  }

  const approval = await startDshRuntime({
    testTools: true,
    replies: [
      {
        script: "tool_call",
        calls: [{ id: "call_appr", name: "mcp__host__needs_approval", input: { note: "重连审批" } }],
      },
      "等待审批",
      "重连后批准完成",
    ],
  });
  try {
    await page.goto(approval.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("请审批后刷新");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("approval-card")).toBeVisible();
    await expect(page.getByTestId("session-item").nth(0)).toHaveClass(/active/);
    await expect(page.getByTestId("session-badge")).toHaveText("待审批");
    await page.reload();
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await expect(page.getByTestId("session-item").nth(0)).toHaveClass(/active/);
    await expect(page.getByTestId("session-badge")).toHaveText("待审批");
    await expect(page.getByTestId("approval-card")).toBeVisible();
    await expect(page.getByTestId("approval-args")).toContainText("重连审批");
    await page.getByTestId("approval-approve").click();
    await expect(page.getByTestId("chat-thread")).toContainText("重连后批准完成");
  } finally {
    stopServer(approval);
    approval.stopMock();
  }
});
