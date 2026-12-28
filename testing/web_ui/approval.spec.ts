import { expect, test } from "@playwright/test";
import { startDshRuntime, stopServer } from "./server";

const APPROVAL_TOOL = "mcp__host__needs_approval";

test("approval card approve continues the turn", async ({ page }) => {
  const server = await startDshRuntime({
    testTools: true,
    replies: [
      { script: "tool_call", calls: [{ id: "call_appr", name: APPROVAL_TOOL, input: { note: "批准路径" } }] },
      "等待审批",
      "批准后续跑完成",
    ],
  });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("请审批");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("approval-card")).toBeVisible();
    await expect(page.getByTestId("approval-tool")).toContainText("needs_approval");
    await expect(page.getByTestId("approval-args")).toContainText("批准路径");
    await expect(page.getByTestId("approval-impact")).not.toHaveText("");
    await expect(page.getByTestId("composer-send")).toBeVisible();
    await page.getByTestId("approval-approve").click();
    await expect(page.getByTestId("approval-card")).toHaveCount(0);
    await expect(page.getByTestId("chat-thread")).toContainText("批准后续跑完成");
  } finally {
    stopServer(server);
    server.stopMock();
  }
});

test("approval card reject continues the turn", async ({ page }) => {
  const server = await startDshRuntime({
    testTools: true,
    replies: [
      { script: "tool_call", calls: [{ id: "call_deny", name: APPROVAL_TOOL, input: { note: "拒绝路径" } }] },
      "等待审批",
      "已按拒绝继续",
    ],
  });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("请拒绝");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("approval-card")).toBeVisible();
    await expect(page.getByTestId("composer-send")).toBeVisible();
    await page.getByTestId("approval-reject").click();
    await expect(page.getByTestId("approval-card")).toHaveCount(0);
    await expect(page.getByTestId("chat-thread")).toContainText("已按拒绝继续");
  } finally {
    stopServer(server);
    server.stopMock();
  }
});

test("busy approve defers until idle and stays on the original session", async ({ page }) => {
  const server = await startDshRuntime({
    testTools: true,
    replies: [
      {
        script: "tool_call",
        calls: [{ id: "call_busy", name: APPROVAL_TOOL, input: { note: "忙碌批准" } }],
      },
      { script: "slow_success", text: "等待审批", delay_s: 3 },
      "忙碌批准后续跑完成",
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
    await page.getByTestId("composer-input").fill("请在运行中审批");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("approval-card")).toBeVisible();
    await expect(page.getByTestId("approval-args")).toContainText("忙碌批准");
    await expect(page.getByTestId("composer-stop")).toBeVisible();
    await expect(page.getByTestId("composer-send")).toHaveCount(0);
    await page.getByTestId("approval-approve").click();
    await expect(page.getByTestId("approval-card")).toBeVisible();
    await expect(page.getByTestId("approval-approve")).toBeDisabled();
    await second.getByTestId("session-switch").click();
    await expect(page.getByTestId("approval-card")).toHaveCount(0);
    await expect(page.getByTestId("chat-thread")).not.toContainText("忙碌批准后续跑完成");
    await expect(page.getByTestId("composer-retry")).toHaveCount(0);
    await expect(first.getByTestId("session-badge")).toHaveText("未读");
    await first.getByTestId("session-switch").click();
    await expect(page.getByTestId("approval-card")).toHaveCount(0);
    await expect(page.getByTestId("chat-thread")).toContainText("忙碌批准后续跑完成");
    await expect(page.getByTestId("composer-send")).toBeVisible();
  } finally {
    stopServer(server);
    server.stopMock();
  }
});

test("two busy approvals resolve one after another without retry", async ({ page }) => {
  const server = await startDshRuntime({
    testTools: true,
    replies: [
      {
        script: "tool_call",
        calls: [
          { id: "call_one", name: APPROVAL_TOOL, input: { note: "第一张卡" } },
          { id: "call_two", name: APPROVAL_TOOL, input: { note: "第二张卡" } },
        ],
      },
      { script: "slow_success", text: "两张都在等", delay_s: 3 },
      "第一张批准后续跑",
      "第二张批准后续跑",
    ],
  });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("请连续审批");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("approval-card")).toHaveCount(2);
    await expect(page.getByTestId("composer-stop")).toBeVisible();
    await expect(page.getByTestId("composer-send")).toHaveCount(0);
    await page.getByTestId("approval-approve").nth(0).click();
    await page.getByTestId("approval-approve").nth(1).click();
    await expect(page.getByTestId("approval-approve").nth(0)).toBeDisabled();
    await expect(page.getByTestId("approval-approve").nth(1)).toBeDisabled();
    await expect(page.getByTestId("chat-thread")).toContainText("第一张批准后续跑");
    await expect(page.getByTestId("chat-thread")).toContainText("第二张批准后续跑");
    await expect(page.getByTestId("approval-card")).toHaveCount(0);
    await expect(page.getByTestId("composer-retry")).toHaveCount(0);
    await expect(page.getByTestId("composer-send")).toBeVisible();
  } finally {
    stopServer(server);
    server.stopMock();
  }
});

test("two busy approvals survive a fast first continuation", async ({ page }) => {
  const server = await startDshRuntime({
    testTools: true,
    replies: [
      {
        script: "tool_call",
        calls: [
          { id: "call_fast_one", name: APPROVAL_TOOL, input: { note: "快续跑甲" } },
          { id: "call_fast_two", name: APPROVAL_TOOL, input: { note: "快续跑乙" } },
        ],
      },
      { script: "slow_success", text: "两张都在等快续跑", delay_s: 3 },
      "第一张快续跑完成",
      "第二张快续跑完成",
    ],
  });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("请连续快审批");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("approval-card")).toHaveCount(2);
    await expect(page.getByTestId("composer-stop")).toBeVisible();
    await expect(page.getByTestId("composer-send")).toHaveCount(0);
    await page.getByTestId("approval-approve").nth(0).click();
    await page.getByTestId("approval-approve").nth(1).click();
    await expect(page.getByTestId("chat-thread")).toContainText("第一张快续跑完成");
    await expect(page.getByTestId("chat-thread")).toContainText("第二张快续跑完成");
    await expect(page.getByTestId("approval-card")).toHaveCount(0);
    await expect(page.getByTestId("composer-retry")).toHaveCount(0);
    await expect(page.getByTestId("composer-send")).toBeVisible();
  } finally {
    stopServer(server);
    server.stopMock();
  }
});
