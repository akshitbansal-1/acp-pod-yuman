/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// `npm run dev` proxies /api to the API service (default: a local port-forward on :8083).
const apiTarget = process.env.OPS_API_URL ?? "http://localhost:8083";

export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": apiTarget } },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["src/test-setup.ts"],
    css: { modules: { classNameStrategy: "non-scoped" } },
  },
});
