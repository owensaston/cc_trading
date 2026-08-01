import { expect, test } from "@playwright/test";

test("browser submits a controlled backtest and renders its immutable experiment", async ({ page }) => {
  const username = process.env.QUANT_E2E_USERNAME;
  const password = process.env.QUANT_E2E_PASSWORD;
  test.skip(!username || !password, "Set local E2E credentials after bootstrap-admin.");

  await page.goto("/login");
  await page.getByLabel("用户名").fill(username!);
  await page.getByLabel("密码").fill(password!);
  await page.getByRole("button", { name: "进入系统" }).click();
  await expect(page.getByText("系统总览")).toBeVisible();
  await page.getByRole("link", { name: /数据中心/ }).click();
  await expect(page.getByText("数据快照")).toBeVisible();
  await page.getByRole("link", { name: /策略研究/ }).click();
  await expect(page.getByText("受控 Python 源码采用不可变版本")).toBeVisible();
  const strategyName = `ETF E2E ${Date.now()}`;
  await page.getByLabel("名称").fill(strategyName);
  await page.getByRole("button", { name: "创建并进入编辑器" }).click();
  await page.getByRole("link", { name: strategyName }).click();
  await expect(page.getByText("受控运行：禁止导入、文件、网络、进程和动态执行。")).toBeVisible();
  await page.getByRole("button", { name: "保存新版本" }).click();
  await expect(page.getByText("版本已保存并锁定")).toBeVisible({ timeout: 30_000 });
  await page.getByRole("link", { name: /新建回测/ }).click();
  await expect(page.getByLabel("股票池 Instrument ID（逗号分隔）")).not.toHaveValue("");
  await page.getByRole("button", { name: "提交持久回测任务" }).click();
  await expect(page).toHaveURL(/\/tasks\//);
  const statusCard = page.getByRole("article").filter({ hasText: "STATUS" });
  await expect(statusCard.getByText("completed", { exact: true })).toBeVisible({ timeout: 120_000 });
  await page.getByRole("link", { name: /打开实验/ }).click();
  await expect(page.getByText("策略净值 vs 510300 ETF代理")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("button", { name: "orders" })).toBeVisible();
  await page.reload();
  await expect(page.getByText("510300仅作为沪深300 ETF代理")).toBeVisible();
});
