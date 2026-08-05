import { expect, test } from "@playwright/test";

test("candlestick workspace renders snapshot bars and experiment markers", async ({ page }) => {
  const username = process.env.QUANT_E2E_USERNAME;
  const password = process.env.QUANT_E2E_PASSWORD;
  test.skip(!username || !password, "Set local E2E credentials after bootstrap-admin.");

  await page.goto("/login");
  await page.getByLabel("用户名").fill(username!);
  await page.getByLabel("密码").fill(password!);
  await page.getByRole("button", { name: "进入系统" }).click();
  await expect(page.getByText("系统总览")).toBeVisible();
  await page.getByRole("link", { name: /行情研究/ }).click();
  await expect(page.getByText("K 线、成交量与市场状态全部来自同一不可变数据快照")).toBeVisible();
  await expect(page.getByLabel("数据快照")).not.toHaveValue("");
  const picker = page.getByRole("textbox", { name: "证券搜索" });
  await expect(picker).toBeVisible();
  await expect(picker).toHaveAttribute("placeholder", /\.SSE/);
  const placeholder = (await picker.getAttribute("placeholder")) || "";
  const code = placeholder.split(" ")[0].split(".")[0];
  await picker.fill(code);
  await page.getByRole("button", { name: new RegExp(code) }).click();
  await expect(page.locator(".candle-chart")).toBeVisible({ timeout: 30_000 });
  await expect(page.locator(".section-title h3", { hasText: code })).toBeVisible();
  await page.getByLabel("价格模式").selectOption("qfq");
  await expect(page.locator(".section-title h3", { hasText: "前复权" })).toBeVisible();
  const experiments = await page.getByLabel("叠加实验标记").locator("option").allTextContents();
  if (experiments.length > 1) {
    await page.getByLabel("叠加实验标记").selectOption({ index: 1 });
    await expect(page.getByText("信号日(订单)")).toBeVisible();
  }
  await page.reload();
  await expect(page.getByLabel("数据快照")).not.toHaveValue("");
});
