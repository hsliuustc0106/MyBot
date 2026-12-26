import { expect, test } from "@playwright/test";
import { startFakeRuntime, stopServer } from "./server";

test("streaming grows then completes", async ({ page }) => {
  const reply = "流式输出会逐渐变长然后完成。";
  const server = await startFakeRuntime({ script: "slow_reply", replyText: reply });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("请慢慢说");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("composer-stop")).toBeVisible();
    const draft = page.locator("[data-testid=chat-thread] .row.assistant .body");
    await expect(draft).not.toHaveText("");
    const first = (await draft.textContent()) ?? "";
    await expect.poll(async () => ((await draft.textContent()) ?? "").length).toBeGreaterThan(first.length);
    await expect(page.getByTestId("message-state")).toHaveText("已完成");
    await expect(page.getByTestId("chat-thread")).toContainText(reply);
    await expect(page.getByTestId("composer-send")).toBeVisible();
  } finally {
    stopServer(server);
  }
});
