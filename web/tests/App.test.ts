import { renderToString } from "@vue/server-renderer";
import { createSSRApp } from "vue";
import { describe, expect, it } from "vitest";

import App from "../src/App.vue";

describe("App", () => {
  it("renders the milestone foundation state", async () => {
    const html = await renderToString(createSSRApp(App));

    expect(html).toContain("A股日频量化工作台");
    expect(html).toContain("工程骨架就绪");
    expect(html.match(/<li>/g)).toHaveLength(5);
  });
});
