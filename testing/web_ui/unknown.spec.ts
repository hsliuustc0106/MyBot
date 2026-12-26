import { expect, test } from "@playwright/test";
import { listMessages, startFakeRuntime, stopServer } from "./server";

test("unknown shows result unknown and allows manual resend", async ({ page }) => {
  const server = await startFakeRuntime({ script: "persist_fail", replyText: "partial" });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("结果未知的一轮");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("message-state")).toHaveText("结果未知");
    await expect(page.getByTestId("chat-thread")).not.toContainText("partial");
    await page.waitForTimeout(800);
    let listed = await listMessages(server.wsUrl);
    expect(listed.filter((item) => typeof item === "object" && item !== null && "role" in item && item.role === "user")).toHaveLength(1);
    await page.getByTestId("message-resend").click();
    await expect(page.getByTestId("message-user-2")).toContainText("结果未知的一轮");
    listed = await listMessages(server.wsUrl);
    expect(listed.filter((item) => typeof item === "object" && item !== null && "role" in item && item.role === "user")).toHaveLength(2);
  } finally {
    stopServer(server);
  }
});
