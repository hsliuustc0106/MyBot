import { expect, test } from "@playwright/test";
import { listMessages, startFakeRuntime, stopServer } from "./server";

test("failed reply keeps prior history", async ({ page }) => {
  const server = await startFakeRuntime({ script: "fail", replyText: "unused" });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("这一轮会失败");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("message-user-0")).toContainText("这一轮会失败");
    await expect(page.getByTestId("message-state")).toHaveText("失败");
    const listed = await listMessages(server.wsUrl);
    expect(listed).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ role: "user", text: "这一轮会失败" }),
        expect.objectContaining({ role: "assistant", status: "failed" }),
      ]),
    );
  } finally {
    stopServer(server);
  }
});
