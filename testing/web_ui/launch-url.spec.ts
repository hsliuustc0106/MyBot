import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "@playwright/test";
import { startFakeRuntime, stopServer } from "./server";

test("launch URL injects server and token", async ({ page }) => {
  const server = await startFakeRuntime({ script: "reply", replyText: "注入成功" });
  try {
    await page.goto(server.httpUrl);
    await expect(page.locator("body")).toContainText("缺少启动参数");
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    expect(page.url()).not.toContain("token=");
    await page.getByTestId("composer-input").fill("你好");
    await page.getByTestId("composer-send").click();
    await expect(page.getByTestId("chat-thread")).toContainText("注入成功");
    const srcRoot = join(import.meta.dirname, "..", "..", "components", "web_ui", "src");
    for (const name of ["main.ts", "launch.ts", "protocol.ts", "session.ts", "app.ts"]) {
      const text = readFileSync(join(srcRoot, name), "utf-8");
      expect(text).not.toContain("local-dev-token");
      expect(text).not.toContain("ws://127.0.0.1");
      expect(text).not.toContain("http://127.0.0.1");
    }
  } finally {
    stopServer(server);
  }
});
