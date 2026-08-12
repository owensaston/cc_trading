import { createPinia } from "pinia";
import { renderToString } from "@vue/server-renderer";
import { createSSRApp, defineComponent } from "vue";
import { createMemoryHistory, createRouter } from "vue-router";
import { describe, expect, it } from "vitest";

import App from "../src/App.vue";

function testRouter() {
  const paths = [
    "/",
    "/research/strategies",
    "/research/backtests/new",
    "/research/experiments",
    "/market",
    "/portfolios",
    "/paper",
    "/data",
    "/tasks",
  ];
  return createRouter({
    history: createMemoryHistory(),
    routes: paths.map((path) => ({ path, component: defineComponent({ template: "<div>page</div>" }) })),
  });
}

describe("App", () => {
  it("renders the M5 research navigation", async () => {
    const router = testRouter();
    await router.push("/");
    await router.isReady();
    const app = createSSRApp(App).use(createPinia()).use(router);
    const html = await renderToString(app);

    expect(html).toContain("A股日频量化工作台");
    expect(html).toContain("M5 · 研究控制平面");
    expect(html).toContain("实验管理");
    expect(html).toContain("行情研究");
  });

  it("keeps the Paper account entry in the application navigation", async () => {
    const router = testRouter();
    await router.push("/");
    await router.isReady();
    const app = createSSRApp(App).use(createPinia()).use(router);
    const html = await renderToString(app);

    expect(html).toContain("Paper 账户");
  });
});
