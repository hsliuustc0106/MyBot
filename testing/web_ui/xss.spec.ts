import { expect, test } from "@playwright/test";
import { startFakeRuntime, stopServer } from "./server";

test("model text is escaped and does not execute", async ({ page }) => {
  const payload = '<img src=x onerror="window.__xss=1"><script>window.__xss=1</script>';
  const server = await startFakeRuntime({ script: "reply", replyText: payload });
  try {
    await page.addInitScript(() => {
      (window as Window & { __xss?: number }).__xss = 0;
    });
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill(payload);
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("message-user-0")).toContainText("<img src=x");
    await expect(page.getByTestId("chat-thread")).toContainText("<script>window.__xss=1</script>");
    await expect(page.locator("[data-testid=chat-thread] img")).toHaveCount(0);
    await expect(page.locator("[data-testid=chat-thread] script")).toHaveCount(0);
    const flagged = await page.evaluate(() => (window as Window & { __xss?: number }).__xss ?? 0);
    expect(flagged).toBe(0);
  } finally {
    stopServer(server);
  }
});
