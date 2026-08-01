import { createPinia } from "pinia";
import { renderToString } from "@vue/server-renderer";
import { createSSRApp, defineComponent } from "vue";
import { createMemoryHistory, createRouter } from "vue-router";
import { describe, expect, it } from "vitest";

import App from "../src/App.vue";

describe("App", () => {
  it("renders the M4 research navigation", async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: "/", component: defineComponent({ template: "<div>dashboard</div>" }) }],
    });
    await router.push("/");
    await router.isReady();
    const app = createSSRApp(App).use(createPinia()).use(router);
    const html = await renderToString(app);

    expect(html).toContain("A股日频量化工作台");
    expect(html).toContain("M4 · RESEARCH CONTROL PLANE");
    expect(html).toContain("实验管理");
  });
});
