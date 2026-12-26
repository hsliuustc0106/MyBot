import { expect, test } from "@playwright/test";
import { listMessages, startFakeRuntime, stopServer } from "./server";

test("seq gap discards draft and reconciles", async ({ page }) => {
  const reply = "缺口之后以历史为准。";
  await page.addInitScript(() => {
    const Original = window.WebSocket;
    const counts = { stateSync: 0, gapApplied: false };
    (window as Window & { __gapProbe?: typeof counts }).__gapProbe = counts;
    class GapSocket extends Original {
      send(data: string | ArrayBufferLike | Blob | ArrayBufferView): void {
        if (typeof data === "string" && data.includes('"method":"state.sync"')) {
          counts.stateSync += 1;
        }
        super.send(data);
      }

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
              counts.gapApplied = true;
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
    const syncAfterOpen = await page.evaluate(() => {
      const probe = (window as Window & { __gapProbe?: { stateSync: number; gapApplied: boolean } })
        .__gapProbe;
      return probe?.stateSync ?? 0;
    });
    expect(syncAfterOpen).toBeGreaterThanOrEqual(1);
    await page.getByTestId("composer-input").fill("制造缺口");
    await page.getByTestId("composer-send").click();
    await expect
      .poll(async () =>
        page.evaluate(() => {
          const probe = (window as Window & { __gapProbe?: { stateSync: number; gapApplied: boolean } })
            .__gapProbe;
          return probe?.gapApplied === true;
        }),
      )
      .toBe(true);
    await expect
      .poll(async () =>
        page.evaluate(() => {
          const probe = (window as Window & { __gapProbe?: { stateSync: number; gapApplied: boolean } })
            .__gapProbe;
          return probe?.stateSync ?? 0;
        }),
      )
      .toBeGreaterThan(syncAfterOpen);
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
