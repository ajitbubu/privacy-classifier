import { vi } from "vitest";

type Handler = (init: RequestInit) => unknown;

/** Route fetch calls by "METHOD /path" to handlers; returns the mock. */
export function mockFetch(routes: Record<string, unknown | Handler>) {
  const fetchMock = vi.fn(async (url: string, init: RequestInit = {}) => {
    const key = `${init.method ?? "GET"} ${url.replace(/^\/api/, "").split("?")[0]}`;
    if (!(key in routes)) return new Response(JSON.stringify({ detail: "not_mocked" }), { status: 404 });
    const value = routes[key];
    const body = typeof value === "function" ? (value as Handler)(init) : value;
    if (body instanceof Response) return body;
    return new Response(JSON.stringify(body), { status: 200 });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

export const HEALTH_OK = { api: "ok", worker: "ok", worker_last_seen_ms: Date.now(), now_ms: Date.now() };
