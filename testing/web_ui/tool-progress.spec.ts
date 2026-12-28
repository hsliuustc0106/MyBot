import { expect, test } from "@playwright/test";
import { startDshRuntime, stopServer } from "./server";

test("tool row stays collapsed until expanded", async ({ page }) => {
  const server = await startDshRuntime({
    replies: [
      {
        script: "tool_call",
        calls: [{ id: "call_time", name: "mcp__host__current_datetime", input: { timezone: "UTC" } }],
      },
      "时间已查到",
    ],
  });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("现在几点");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("tool-row")).toBeVisible();
    await expect(page.getByTestId("tool-row-toggle")).toContainText("current_datetime");
    await expect(page.getByTestId("tool-row-toggle")).toHaveText(/current_datetime · completed · \d+ms/);
    await expect(page.getByTestId("tool-row-detail")).toHaveCount(0);
    await page.getByTestId("tool-row-toggle").click();
    await expect(page.getByTestId("tool-row-detail")).toBeVisible();
    await expect(page.getByTestId("tool-row-detail")).not.toHaveText("");
    await expect(page.locator("[data-testid=tool-row-detail] img")).toHaveCount(0);
    await expect(page.locator("[data-testid=tool-row-detail] script")).toHaveCount(0);
    await expect(page.getByTestId("chat-thread")).toContainText("时间已查到");
  } finally {
    stopServer(server);
    server.stopMock();
  }
});
