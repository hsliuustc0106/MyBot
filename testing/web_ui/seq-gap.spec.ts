import { expect, test } from "@playwright/test";
import { listMessages, startFakeRuntime, stopServer } from "./server";

test("seq gap discards draft and reconciles", async ({ page }) => {
  const reply = "缺口之后以历史为准。";
  await page.addInitScript(() => {
    const Original = window.WebSocket;
    class GapSocket extends Original {
      addEventListener(
        type: string,
        listener: EventListenerOrEventListenerObject,
        options?: boolean | AddEventListenerOptions,
      ): void {
        if (type !== "message" || typeof listener !== "function") {
          super.addEventListener(type, listener, options);
          return;
        }
        const wrapped = (event: Event): void => {
          if (!(event instanceof MessageEvent) || typeof event.data !== "string") {
            listener(event);
            return;
          }
          let data = event.data;
          try {
            const payload = JSON.parse(data) as { event?: string; params?: { seq?: number } };
            if (payload.event === "message.delta" && payload.params?.seq === 2) {
              data = data.replace('"seq":2', '"seq":9').replace('"seq": 2', '"seq": 9');
            }
          } catch {
            listener(event);
            return;
          }
          listener(new MessageEvent("message", { data }));
        };
        super.addEventListener(type, wrapped, options);
      }
    }
    window.WebSocket = GapSocket as typeof WebSocket;
  });
  const server = await startFakeRuntime({ script: "slow_reply", replyText: reply });
  try {
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await page.getByTestId("composer-input").fill("制造缺口");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("message-state")).toHaveText("已完成");
    await expect(page.getByTestId("chat-thread")).toContainText(reply);
    const listed = await listMessages(server.wsUrl);
    const assistant = listed.find(
      (item) => typeof item === "object" && item !== null && "role" in item && item.role === "assistant",
    );
    expect(assistant).toEqual(expect.objectContaining({ status: "completed", text: reply }));
  } finally {
    stopServer(server);
  }
});
