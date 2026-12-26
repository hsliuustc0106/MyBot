import { expect, test } from "@playwright/test";
import { startDshRuntime, stopServer } from "./server";

test("time Q&A", async ({ page }) => {
  const server = await startDshRuntime({ replies: ["现在是 15:04"] });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("现在几点？");
    await page.getByTestId("composer-input").press("Enter");
    await expect(page.getByTestId("message-assistant-1")).toContainText("现在是 15:04");
    await expect(page.getByTestId("time-separator")).toBeVisible();
  } finally {
    stopServer(server);
    server.stopMock();
  }
});
