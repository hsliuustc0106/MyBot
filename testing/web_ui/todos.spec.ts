import { expect, test } from "@playwright/test";
import { seedTodos, startFakeRuntime, stopServer } from "./server";

test("todo list complete and due banner", async ({ page }) => {
  const server = await startFakeRuntime({ script: "reply", replyText: "收到" });
  try {
    await seedTodos(server.dataDir, [
      { title: "买牛奶", due_at: "overdue" },
      { title: "普通待办" },
    ]);
    await page.goto(server.launchUrl);
    await expect(page.getByTestId("connection-status")).toHaveText("已连接");
    await expect(page.getByTestId("todo-due-banner")).toContainText("买牛奶");
    await expect(page.getByTestId("todo-item")).toHaveCount(2);
    await page.getByTestId("todo-item").filter({ hasText: "买牛奶" }).getByTestId("todo-complete").click();
    await expect(page.getByTestId("todo-item")).toHaveCount(1);
    await expect(page.getByTestId("todo-due-banner")).toBeHidden();
  } finally {
    stopServer(server);
  }
});
