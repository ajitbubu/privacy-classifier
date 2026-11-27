/**
 * Dev server and local "preview" server share one proxy (eng D5):
 *   - binds 127.0.0.1 only;
 *   - /api/* -> the API on 127.0.0.1:8000.
 *   - Without PII_UI_API_KEY (the default): nothing is added. Each person signs
 *     in on the app's sign-in page and is known by their session cookie.
 *   - With PII_UI_API_KEY (one person's own machine): X-API-Key is added here,
 *     so there is no sign-in and everyone who can reach this port acts as that
 *     person. The key is read by Node and never handed to the browser bundle
 *     (no `define`, no VITE_ prefix); scripts/check-bundle.mjs checks.
 *   - any X-API-Key the browser sends is dropped, in both modes;
 *   - checkUiRequest (src/proxyGuard.ts) runs before the proxy.
 */
/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import type { Connect, Plugin, ProxyOptions } from "vite";
import { defineConfig } from "vite";

import { allowedHostsFor, apiPath, checkUiRequest, forwardFor } from "./src/proxyGuard";

const PORT = Number(process.env.PII_UI_PORT ?? 5173);
const API = process.env.PII_UI_API_TARGET ?? "http://127.0.0.1:8000";

/** The key to add to every request, or null: people sign in themselves. */
function apiKey(): string | null {
  const key = process.env.PII_UI_API_KEY ?? "";
  if (key === "") return null;
  if (key.length < 32) {
    throw new Error("PII_UI_API_KEY, when set, must hold the person's API key (32+ characters)");
  }
  return key;
}

function guard(): Plugin {
  const allowed = allowedHostsFor(PORT);
  const refuse = (res: Parameters<Connect.NextHandleFunction>[1], status: number,
                  detail: string) => {
    res.statusCode = status;
    res.setHeader("Content-Type", "application/json");
    res.end(JSON.stringify({ detail }));
  };
  // Mounted at the root: connect's use("/api") skips "/apiv1", which the proxy
  // would still forward. apiPath decides for both.
  const middleware: Connect.NextHandleFunction = (req, res, next) => {
    const kind = apiPath(req.url ?? "/");
    if (kind === null) return next();
    if (kind === "refuse") return refuse(res, 404, "not_found");
    const error = checkUiRequest({ method: req.method ?? "GET", headers: req.headers }, allowed);
    if (error === null) return next();
    refuse(res, 403, error);
  };
  return {
    name: "pii-proxy-guard",
    configureServer(server) {
      server.middlewares.use(middleware);
    },
    configurePreviewServer(server) {
      server.middlewares.use(middleware);
    },
  };
}

function proxy(): Record<string, ProxyOptions> {
  const key = apiKey();
  return {
    // A "^" key is a RegExp in Vite: only "/api/..." is forwarded (see apiPath).
    "^/api/": {
      target: API,
      changeOrigin: true,
      rewrite: (path) => path.replace(/^\/api(?=\/)/, ""),
      configure(server) {
        server.on("proxyReq", (proxyReq, req) => {
          forwardFor(proxyReq, req.socket.remoteAddress);
          proxyReq.removeHeader("x-api-key");
          if (key !== null) proxyReq.setHeader("X-API-Key", key);
        });
      },
    },
  };
}

export default defineConfig(({ command }) => {
  // Vitest loads this file too; tests never proxy, so they need no key.
  const serving = command === "serve" && !process.env.VITEST;
  // cors: false: never answer a preflight, so no other origin can call the API
  // through this proxy, with a person's session or an added key (src/proxyGuard.ts).
  const shared = { host: "127.0.0.1", port: PORT, strictPort: true, cors: false,
                   allowedHosts: ["localhost", "127.0.0.1"] };
  return {
    plugins: [react(), guard()],
    server: serving ? { ...shared, proxy: proxy() } : shared,
    preview: { ...shared, proxy: serving ? proxy() : undefined },
    // web W49: every image is its own file, never a data: URL: the production server's CSP
    // allows images only from 'self' and blob: (src/pii_app/server.py).
    build: { assetsInlineLimit: 0 },
    test: { environment: "jsdom", setupFiles: ["./src/test-setup.ts"], include: ["src/**/*.test.{ts,tsx}"] },
  };
});
