import { defineConfig } from "@playwright/test";

// Real API + worker (e2e/stack.mjs) behind the real local proxy (vite), and the
// production entry point over https (e2e/production.spec.ts, serve S6).
const KEY = "e2e-reviewer-key-0123456789abcdef0123456789";

export default defineConfig({
  testDir: "e2e",
  workers: 1,
  timeout: 90_000,
  expect: { timeout: 20_000 },
  use: { baseURL: "http://127.0.0.1:5174", viewport: { width: 1440, height: 1000 } },
  webServer: [
    // Ready once the production server, started last, answers over https.
    { command: "node e2e/stack.mjs", url: "https://127.0.0.1:8767/health", ignoreHTTPSErrors: true,
      timeout: 120_000, env: { PII_E2E_API_PORT: "8766", PII_E2E_HTTPS_PORT: "8767" } },
    { command: "npx vite --logLevel warn", url: "http://127.0.0.1:5174", timeout: 60_000,
      env: { PII_UI_PORT: "5174", PII_UI_API_KEY: KEY, PII_UI_API_TARGET: "http://127.0.0.1:8766" } },
    // A second proxy that adds no key: people sign in (e2e/login.spec.ts).
    { command: "npx vite --logLevel warn", url: "http://127.0.0.1:5175", timeout: 60_000,
      env: { PII_UI_PORT: "5175", PII_UI_API_KEY: "", PII_UI_API_TARGET: "http://127.0.0.1:8766" } },
  ],
});
