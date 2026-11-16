import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import { api, setSessionCsrf } from "../api/client";
import { mockFetch } from "../test/mockApi";
import { SessionGate, useSession } from "./SessionGate";

afterEach(() => { vi.unstubAllGlobals(); setSessionCsrf(null); window.sessionStorage.clear(); });

const SESSION = { actor: "Priya N.", signed_in_with: "session", csrf: "csrf-value", expires_ms: 1 };
const unauthorized = () => new Response(JSON.stringify({ detail: "unauthorized" }), { status: 401 });

function Inside() {
  const { session, signOut } = useSession();
  return (<>
    <h1>The app</h1>
    <p>{session ? `${session.actor} via ${session.signed_in_with}` : "nobody"}</p>
    <button onClick={() => void signOut()}>Sign Out</button>
    <button onClick={() => void api.rescan("s1").catch(() => {})}>Write</button>
    <button onClick={() => void api.catalog().catch(() => {})}>Read</button>
  </>);
}
const show = () => render(<SessionGate><Inside /></SessionGate>);
const headersOf = (call: unknown[]) => (call[1] as RequestInit).headers as Record<string, string>;

describe("Session gate", () => {
  it("shows only the sign-in form to someone who is not signed in", async () => {
    mockFetch({ "GET /v1/session": unauthorized });
    show();
    expect(await screen.findByRole("heading", { name: "Sign in to AI Data Discovery" })).toBeTruthy();
    expect(screen.queryByText("The app")).toBeNull();
    expect((screen.getByLabelText("Your API key") as HTMLInputElement).type).toBe("password");
  });

  it("signs in, forgets the key, and sends the session's CSRF value on writes", async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch({
      "GET /v1/session": unauthorized, "POST /v1/session": SESSION,
      "POST /v1/upload-scans/s1/rescan": { id: "s1" } });
    show();
    const field = await screen.findByLabelText("Your API key") as HTMLInputElement;
    await user.type(field, "my-secret-key-0123456789");
    await user.click(screen.getByRole("button", { name: "Sign In" }));
    expect(await screen.findByText("Priya N. via session")).toBeTruthy();

    const signIn = fetchMock.mock.calls.find(([url, init]) =>
      String(url).endsWith("/v1/session") && (init as RequestInit).method === "POST")!;
    expect(JSON.parse((signIn[1] as RequestInit).body as string)).toEqual({ api_key: "my-secret-key-0123456789" });
    expect(String(signIn[0])).not.toContain("my-secret-key");  // never in a URL
    expect(window.sessionStorage.length).toBe(0);
    expect(document.body.innerHTML).not.toContain("my-secret-key");

    await user.click(screen.getByRole("button", { name: "Write" }));
    const write = fetchMock.mock.calls.find(([url]) => String(url).endsWith("/rescan"))!;
    expect(headersOf(write)["X-PII-Session-CSRF"]).toBe("csrf-value");
    expect(headersOf(write)["X-PII-CSRF"]).toBe("1");
  });

  it("explains a key that wasn't recognised and clears the field", async () => {
    const user = userEvent.setup();
    mockFetch({ "GET /v1/session": unauthorized, "POST /v1/session": unauthorized });
    show();
    const field = await screen.findByLabelText("Your API key") as HTMLInputElement;
    await user.type(field, "wrong-key");
    await user.click(screen.getByRole("button", { name: "Sign In" }));
    expect((await screen.findByRole("alert")).textContent).toContain("That key wasn't recognised");
    expect(field.value).toBe("");
    expect(screen.queryByText("The app")).toBeNull();
  });

  it("keeps a session across a reload", async () => {
    mockFetch({ "GET /v1/session": SESSION });
    show();
    expect(await screen.findByText("Priya N. via session")).toBeTruthy();
  });

  it("needs no sign-in when the proxy adds a key", async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch({
      "GET /v1/session": { actor: "alex", signed_in_with: "api_key", csrf: null, expires_ms: null },
      "POST /v1/upload-scans/s1/rescan": { id: "s1" } });
    show();
    expect(await screen.findByText("alex via api_key")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Write" }));
    const write = fetchMock.mock.calls.find(([url]) => String(url).endsWith("/rescan"))!;
    expect(headersOf(write)["X-PII-Session-CSRF"]).toBeUndefined();
  });

  it("signs out, and goes back to sign-in when the session ends by itself", async () => {
    const user = userEvent.setup();
    const routes: Record<string, unknown> = {
      "GET /v1/session": SESSION, "DELETE /v1/session": () => new Response(null, { status: 204 }),
      "GET /v1/catalog": unauthorized };
    const fetchMock = mockFetch(routes);
    show();
    await screen.findByText("Priya N. via session");
    await user.click(screen.getByRole("button", { name: "Read" }));  // 401: the session expired
    expect(await screen.findByRole("heading", { name: "Sign in to AI Data Discovery" })).toBeTruthy();

    routes["POST /v1/session"] = SESSION;
    await user.type(screen.getByLabelText("Your API key"), "my-secret-key-0123456789");
    await user.click(screen.getByRole("button", { name: "Sign In" }));
    await screen.findByText("Priya N. via session");
    await user.click(screen.getByRole("button", { name: "Sign Out" }));
    expect(await screen.findByRole("heading", { name: "Sign in to AI Data Discovery" })).toBeTruthy();
    await waitFor(() => expect(fetchMock.mock.calls.some(([url, init]) =>
      String(url).endsWith("/v1/session") && (init as RequestInit).method === "DELETE")).toBe(true));
  });

  it("still shows the app when the API can't say who is signed in", async () => {
    mockFetch({});  // 404 for everything: not a 401
    show();
    expect(await screen.findByText("nobody")).toBeTruthy();
  });
});
