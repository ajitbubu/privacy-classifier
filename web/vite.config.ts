/**
 * Dev server and local "preview" server share one proxy (eng D5):
 *   - binds 127.0.0.1 only;
 *   - /api/* -> the API on 127.0.0.1:8000, with X-API-Key added here from
 *     PII_UI_API_KEY. The key is read by Node and never handed to the browser
 *     bundle (no `define`, no VITE_ prefix); scripts/check-bundle.mjs checks.
 *   - any X-API-Key the browser sends is dropped;
 *   - checkUiRequest (src/proxyGuard.ts) runs before the proxy.
 */
/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import type { Connect, Plugin, ProxyOptions } from "vite";
import { defineConfig } from "vite";

import { allowedHostsFor, checkUiRequest } from "./src/proxyGuard";

const PORT = Number(process.env.PII_UI_PORT ?? 5173);
const API = process.env.PII_UI_API_TARGET ?? "http://127.0.0.1:8000";

function apiKey(): string {
  const key = process.env.PII_UI_API_KEY ?? "";
  if (key.length < 32) {
    throw new Error("PII_UI_API_KEY must hold the person's API key (32+ characters)");
  }
  return key;
}

function guard(): Plugin {
  const allowed = allowedHostsFor(PORT);
  const middleware: Connect.NextHandleFunction = (req, res, next) => {
    const error = checkUiRequest({ method: req.method ?? "GET", headers: req.headers }, allowed);
    if (error === null) return next();
    res.statusCode = 403;
    res.setHeader("Content-Type", "application/json");
    res.end(JSON.stringify({ detail: error }));
  };
  return {
    name: "pii-proxy-guard",
    configureServer(server) {
      server.middlewares.use("/api", middleware);
    },
    configurePreviewServer(server) {
      server.middlewares.use("/api", middleware);
    },
  };
}

function proxy(): Record<string, ProxyOptions> {
  const key = apiKey();
  return {
    "/api": {
      target: API,
      changeOrigin: true,
      rewrite: (path) => path.replace(/^\/api/, ""),
      configure(server) {
        server.on("proxyReq", (proxyReq) => {
          proxyReq.removeHeader("x-api-key");
          proxyReq.setHeader("X-API-Key", key);
        });
      },
    },
  };
}

export default defineConfig(({ command }) => {
  // Vitest loads this file too; tests never proxy, so they need no key.
  const serving = command === "serve" && !process.env.VITEST;
  const shared = { host: "127.0.0.1", port: PORT, strictPort: true,
                   allowedHosts: ["localhost", "127.0.0.1"] };
  return {
    plugins: [react(), guard()],
    server: serving ? { ...shared, proxy: proxy() } : shared,
    preview: { ...shared, proxy: serving ? proxy() : undefined },
    test: { environment: "jsdom", setupFiles: ["./src/test-setup.ts"], include: ["src/**/*.test.{ts,tsx}"] },
  };
});
