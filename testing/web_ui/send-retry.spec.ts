import { expect, test } from "@playwright/test";
import { startFakeRuntime, stopServer } from "./server";

test("send failure retries with a new operation", async ({ page }) => {
  await page.addInitScript(() => {
    const Original = window.WebSocket;
    let dropNextSend = true;
    class FlakySocket extends Original {
      send(data: string | ArrayBufferLike | Blob | ArrayBufferView): void {
        if (dropNextSend && typeof data === "string" && data.includes('"method":"message.send"')) {
          dropNextSend = false;
          this.close();
          return;
        }
        super.send(data);
      }
    }
    window.WebSocket = FlakySocket as typeof WebSocket;
  });
  const server = await startFakeRuntime({ script: "reply", replyText: "重试成功" });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("请重试");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("composer-retry")).toBeVisible();
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-retry").getByRole("button", { name: "重试" }).click();
    await expect(page.getByTestId("chat-thread")).toContainText("重试成功");
  } finally {
    stopServer(server);
  }
});
