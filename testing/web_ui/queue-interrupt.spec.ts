import { expect, test } from "@playwright/test";
import { startFakeRuntime, stopServer } from "./server";

test("queue edit cancel and interrupt send", async ({ page }) => {
  const server = await startFakeRuntime({ script: "stall", replyText: "不该出现的正文" });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("先跑起来");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("composer-stop")).toBeVisible();
    await expect(page.getByTestId("chat-thread")).toContainText("...");
    await page.getByTestId("composer-input").fill("排进队列");
    await page.getByTestId("composer-queue").click();
    await expect(page.getByTestId("queue-item")).toHaveCount(1);
    await expect(page.getByTestId("queue-edit")).toHaveValue("排进队列");
    await page.getByTestId("queue-edit").fill("改过的排队");
    await page.getByTestId("queue-edit").press("Enter");
    await expect(page.getByTestId("queue-edit")).toHaveValue("改过的排队");
    await page.getByTestId("composer-input").fill("再排一条");
    await page.getByTestId("composer-queue").click();
    await expect(page.getByTestId("queue-item")).toHaveCount(2);
    await page.getByTestId("queue-cancel").nth(1).click();
    await expect(page.getByTestId("queue-item")).toHaveCount(1);
    await page.getByTestId("composer-input").fill("打断后重发");
    await page.getByTestId("composer-interrupt").click();
    await expect(page.getByTestId("message-state").first()).toHaveText("已取消");
    await expect(page.getByTestId("chat-thread")).toContainText("打断后重发");
    await expect(page.getByTestId("chat-thread")).not.toContainText("不该出现的正文");
  } finally {
    stopServer(server);
  }
});

test("queued item auto-sends after the current run finishes", async ({ page }) => {
  const reply = "当前轮完成后队列会自动发出。";
  const server = await startFakeRuntime({ script: "slow_reply", replyText: reply, slowDelayS: 0.6 });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("先慢慢跑");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("composer-stop")).toBeVisible();
    await expect(page.getByTestId("message-state").first()).toHaveText("流式中");
    await page.getByTestId("composer-input").fill("排进队列");
    await page.getByTestId("composer-queue").click();
    await expect(page.getByTestId("queue-item")).toHaveCount(1);
    await page.getByTestId("queue-edit").fill("改过的排队");
    await page.getByTestId("queue-edit").press("Enter");
    await expect(page.getByTestId("queue-edit")).toHaveValue("改过的排队");
    await expect(page.getByTestId("chat-thread")).toContainText(reply);
    await expect(page.getByTestId("chat-thread")).toContainText("改过的排队");
    await expect(page.getByTestId("queue-item")).toHaveCount(0);
    await expect(page.getByTestId("composer-send")).toBeVisible();
    await expect(page.getByTestId("message-user-2")).toContainText("改过的排队");
    await expect(page.getByTestId("message-state").last()).toHaveText("已完成");
  } finally {
    stopServer(server);
  }
});
