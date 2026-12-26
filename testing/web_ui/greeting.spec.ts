import { expect, test } from "@playwright/test";
import { startDshRuntime, stopServer } from "./server";

test("greeting", async ({ page }) => {
  const server = await startDshRuntime({ replies: ["你好，我是 MyBot"] });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("你好");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("chat-thread")).toContainText("你好，我是 MyBot");
    await expect(page.getByTestId("message-user-0")).toContainText("你好");
    await expect(page.getByTestId("message-state")).toHaveText("已完成");
  } finally {
    stopServer(server);
    server.stopMock();
  }
});
