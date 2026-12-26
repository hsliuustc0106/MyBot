import { expect, test } from "@playwright/test";
import { listMessages, startFakeRuntime, stopServer } from "./server";

test("history.clear empties the thread", async ({ page }) => {
  const server = await startFakeRuntime({ script: "reply", replyText: "可清空的回复" });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("先说一句");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("chat-thread")).toContainText("可清空的回复");
    await page.getByTestId("history-clear").click();
    await expect(page.getByTestId("message-user-0")).toHaveCount(0);
    await expect(page.getByTestId("chat-thread")).not.toContainText("可清空的回复");
    expect(await listMessages(server.wsUrl)).toEqual([]);
  } finally {
    stopServer(server);
  }
});
