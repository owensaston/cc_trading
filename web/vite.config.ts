import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": process.env.QUANT_WEB_API_PROXY || "http://127.0.0.1:8000",
    },
  },
  test: {
    environment: "happy-dom",
    exclude: ["e2e/**", "node_modules/**", "dist/**"],
  },
});
