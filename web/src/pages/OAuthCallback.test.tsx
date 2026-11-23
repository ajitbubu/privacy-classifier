import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { mockFetch } from "../test/mockApi";
import { OAuthCallback } from "./OAuthCallback";

afterEach(() => { vi.unstubAllGlobals(); window.history.replaceState(null, "", "/"); });

// web W43c: the provider's answer comes to this page (not to /api); it posts it once, from this
// origin, and the code leaves the address bar at once.
describe("OAuthCallback", () => {
  it("finishes the sign-in once and takes the code out of the address", async () => {
    const posts: unknown[] = [];
    mockFetch({ "POST /v1/oauth/sign-ins/st-1/finish": (init: RequestInit) => {
      posts.push(JSON.parse(String(init.body)));
      return { done: true, ok: true, username: "integration@acme.example" };
    } });
    window.history.replaceState(null, "", "/oauth/callback?code=c-not-real&state=st-1");
    render(<OAuthCallback />);
    expect(window.location.search).toBe("");
    expect(await screen.findByText(/Signed in as integration@acme\.example/)).toBeTruthy();
    expect(posts).toEqual([{ code: "c-not-real", error: null }]);
  });

  it("says why when the sign-in was declined", async () => {
    mockFetch({ "POST /v1/oauth/sign-ins/st-2/finish": { done: true, ok: false, code: "oauth_denied" } });
    window.history.replaceState(null, "", "/oauth/callback?error=access_denied&state=st-2");
    render(<OAuthCallback />);
    expect((await screen.findByRole("alert")).textContent).toContain("The sign-in was declined.");
  });
});
