import { expect, test } from "@playwright/test";
import { listMessages, startFakeRuntime, stopServer } from "./server";

test("reconnect rebuilds draft and continues", async ({ page }) => {
  const reply = "重连之后草稿继续增长直到完成。";
  await page.addInitScript(() => {
    const Original = window.WebSocket;
    const sockets: WebSocket[] = [];
    class TrackedSocket extends Original {
      constructor(url: string | URL, protocols?: string | string[]) {
        super(url, protocols);
        sockets.push(this);
      }
    }
    window.WebSocket = TrackedSocket as typeof WebSocket;
    (window as Window & { __closeChatSockets?: () => void }).__closeChatSockets = () => {
      for (const socket of sockets) {
        socket.close();
      }
    };
  });
  const server = await startFakeRuntime({ script: "slow_reply", replyText: reply });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("断线再连");
    await page.getByTestId("composer-send").click();
    const draft = page.locator("[data-testid=chat-thread] .row.assistant .body");
    await expect(draft).not.toHaveText("");
    const before = (await draft.textContent()) ?? "";
    await page.evaluate(() => {
      const closer = (window as Window & { __closeChatSockets?: () => void }).__closeChatSockets;
      closer?.();
    });
    await expect(page.getByTestId("connection-status")).toHaveText("已断开");
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await expect(page.getByTestId("message-state").first()).toHaveText(/流式中|已完成/);
    await expect
      .poll(async () => ((await draft.textContent()) ?? "").length)
      .toBeGreaterThanOrEqual(before.length);
    await expect(page.getByTestId("message-state")).toHaveText("已完成");
    const listed = await listMessages(server.wsUrl);
    const assistant = listed.find(
      (item) => typeof item === "object" && item !== null && "role" in item && item.role === "assistant",
    );
    expect(assistant).toEqual(expect.objectContaining({ status: "completed", text: reply }));
    await expect(page.getByTestId("chat-thread")).toContainText(reply);
  } finally {
    stopServer(server);
  }
});
