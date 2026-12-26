import { expect, test } from "@playwright/test";
import { listMessages, startFakeRuntime, stopServer } from "./server";

test("stop shows cancelled placeholder without body", async ({ page }) => {
  const server = await startFakeRuntime({ script: "stall", replyText: "不该出现的正文" });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("请停下");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("composer-stop")).toBeVisible();
    await expect(page.getByTestId("chat-thread")).toContainText("...");
    await page.getByTestId("composer-stop").click();
    await expect(page.getByTestId("message-state")).toHaveText("已取消");
    await expect(page.getByTestId("chat-thread")).not.toContainText("...");
    await expect(page.getByTestId("chat-thread")).not.toContainText("不该出现的正文");
    const listed = await listMessages(server.wsUrl);
    const assistant = listed.find(
      (item) => typeof item === "object" && item !== null && "role" in item && item.role === "assistant",
    );
    expect(assistant).toEqual(expect.objectContaining({ status: "cancelled" }));
    expect(assistant).not.toHaveProperty("text");
  } finally {
    stopServer(server);
  }
});
