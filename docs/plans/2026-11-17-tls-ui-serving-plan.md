# Plan: TLS and a production way to serve the UI

Status: approved 2026-11-17 (decisions below); complete 2026-11-18 (S1-S4 2026-11-17,
S5-S7 2026-11-18).
Closes the CLAUDE.md production gap "TLS in front of the API and a production way to serve
the UI".

## Where things stand

- The UI is served by Vite (`vite` or `vite preview`) on 127.0.0.1, a development server.
  Its proxy (web/vite.config.ts) forwards `/api/*` to the API on 127.0.0.1:8000 and is
  also the browser's first line of defence (web/src/proxyGuard.ts):
  - Host must be ours (DNS rebinding);
  - `Sec-Fetch-Site: cross-site` is refused;
  - writes need our Origin and `X-PII-CSRF: 1`;
  - any `X-API-Key` the browser sends is dropped;
  - the client address is set from the socket (`X-Forwarded-For`);
  - optional `PII_UI_API_KEY` mode adds one person's key (single-user only).
- The API already has the second layer: session cookie (HttpOnly, SameSite=Strict, Secure
  over https or with `PII_SESSION_COOKIE_SECURE=1`), a per-session CSRF value on every
  write, the `X-PII-CSRF` middleware, roles, size limits, sign-in limits per client.
- Nothing serves TLS. The image (Dockerfile) has the CLI, API and worker, but no built UI
  and no Node. compose.yaml and the Kubernetes manifests cover the scheduled scanner only.

## Goal

One supported way to run the upload product (API + worker + UI) on a server that people
reach over HTTPS from their browsers, without Vite or Node at runtime, keeping every check
the proxy does today.

Not in scope: single sign-on (people still sign in with their own API key), multi-replica
API, a Kubernetes chart for the upload product (follows once this works in compose).

## Proposed design

1. **The API process serves the built UI (D2).** A small ASGI entry point
   (`pii_app.server:app`) mounts:
   - `/api/...` -> the API, prefix stripped, behind a Python port of proxyGuard (Host,
     Sec-Fetch-Site, Origin `https://<host>`, `X-PII-CSRF` on writes, drop `X-API-Key`
     from browsers);
   - `/v1/...` -> the API as today, for API-key clients (CLI, scripts), no browser checks;
   - everything else -> `web/dist` (`PII_UI_DIR`), with `index.html` for client routes.
   One origin, so no CORS; the browser never talks to anything else.
2. **Allowed hosts are configured (`PII_UI_HOSTS`, required).** The Host and Origin checks
   use it instead of 127.0.0.1/localhost. Starting without it is an error, not a default.
3. **TLS (D1).** Either uvicorn terminates it (`--ssl-certfile/--ssl-keyfile`), or a
   reverse proxy the customer runs does, with `--forwarded-allow-ips` set to that proxy and
   `PII_SESSION_COOKIE_SECURE=1`. Plain http is refused unless an explicit local flag is
   set, so a misconfigured install fails rather than sending cookies in clear.
4. **Response headers.** `Strict-Transport-Security`, a CSP that allows only `'self'`
   (checked against the built bundle: no inline script), `frame-ancestors 'none'`,
   `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`; `Cache-Control:
   no-store` on `/api` and `/v1`.
5. **`PII_UI_API_KEY` stays a Vite-only, single-user mode (D3).** The production entry
   point refuses to start if it is set.
6. **Image and compose.** A Node build stage writes `web/dist` into the image (no Node at
   runtime). A compose file runs `api` (the entry point above) and `worker`; certificates
   come in as secrets. (Built as deploy/compose.upload.yaml, its own project, rather than
   services in compose.yaml next to the scanner: see S5.)
7. **Vite stays for development** with its proxy unchanged. The guard rules live in one
   table both implementations are tested against, so they cannot drift.

## Tasks

| ID | Task | Verify |
|---|---|---|
| S1 | `pii_app.server` entry point: mounts, SPA fallback, `PII_UI_DIR`, `PII_UI_HOSTS` (done 2026-11-17: tests/integration/test_server.py; also refuses `PII_UI_API_KEY` (D3), hidden files and symbolic links; `/docs` and `/openapi.json` are not served) | pytest with a built-dist fixture |
| S2 | Python guard, from a shared case table also used by proxyGuard.test.ts (done 2026-11-17: web/src/proxyGuard.cases.json, 20 requests and 9 paths; X-API-Key dropped on `/api`) | the same cases pass in pytest and vitest |
| S3 | TLS: uvicorn certificate options, http refused by default, Secure cookie, HSTS (done 2026-11-17: `https_required`; X-Forwarded-Proto believed only from `--forwarded-allow-ips`; HSTS one year, not includeSubDomains; `PII_UI_ALLOW_HTTP=1` for a trial on one machine) | pytest over a self-signed cert |
| S4 | Security headers and CSP; bundle check that the build has no inline script (done 2026-11-17: on every response, API answers and refusals too; `script-src 'self'`; `style-src` also allows inline, because the design system (web/src/ds/bundle.js) adds its `<style>` elements at runtime and a headless Chromium run showed them blocked without it; `X-Frame-Options: DENY` beside `frame-ancestors 'none'`; `no-store` on `/api`, `/v1` and `/health` replaces whatever the API set; the bundle check also refuses `on...=` handlers and `javascript:` URLs) | pytest; `npm run check:bundle` |
| S5 | Dockerfile Node build stage; compose `api` + `worker`; deploy/smoke.sh signs in over https (done 2026-11-18: the build stage also runs the bundle check; the UI is at /opt/pii-ui, no Node at runtime; the upload product is its own file, deploy/compose.upload.yaml, not services in compose.yaml: that file requires the scanner's share (`PII_SOURCE_DIR`), and the two products need not share a store; `migrate` and `worker` have no network; smoke.sh checks the page, CSP, HSTS, a Secure session cookie, sign-in refused without our Origin, and the worker running) | CI image job |
| S6 | Playwright e2e against the production entry point over https (sign in, upload, redact) (done 2026-11-18: web/e2e/production.spec.ts; e2e/stack.mjs builds the UI into its temp folder and starts pii_app.server with a throwaway certificate on the same store; checks the headers, a Secure cookie, the exact redacted copy, a reload of an app route, no CSP violation in the whole flow, and the server's own refusals: foreign Origin, `/apiv1`, X-API-Key on `/api`, a write without the session's CSRF value) | CI e2e job |
| S7 | README, runbook, CLAUDE.md; remove the production gap (done 2026-11-18: README "The web UI on a server"; docs/runbooks/upload-server.md; deploy/proxy/nginx.conf and Caddyfile, which forward to the API's https port and verify its certificate, run by deploy/smoke.sh in front of the stack; `PII_FORWARDED_ALLOW_IPS` in the compose file; the CI job names say what they check) | review |

Effort: about a day of Claude Code work, plus review. S1-S4 are independent of D1.

## Security implications

- Moving the guard from Node to Python is the main risk: a check missed in the port opens
  CSRF or DNS rebinding. The shared case table (S2) and the e2e run (S6) are the defence.
- Serving the UI from the API process means a UI path bug runs in the process that holds
  the storage key. Static files only, from a fixed directory, no symlinks followed.
- The API becomes reachable from other machines for the first time. Sign-in limits per
  client (behind a proxy: `--forwarded-allow-ips`) and the size limits already exist; the
  rest of the threat model (role checks, no values returned) is unchanged.

## Decisions (2026-11-17)

- **D1 TLS termination: a reverse proxy the customer runs.** They already manage
  certificates there; the docs give nginx and Caddy examples. uvicorn's own TLS options
  stay supported for small installs. Not chosen: uvicorn only; shipping a Caddy container.
- **D2 The API process serves the UI**, one origin, with the Python guard tested against
  the same cases as proxyGuard.ts. Not chosen: a separate static server whose config would
  copy the guard by hand.
- **D3 `PII_UI_API_KEY` is refused by the production entry point.** It stays a
  single-user mode of the Vite dev server.
- **D4 Citation prefix `serve`** (`serve S3`, `serve D2`), registered in
  docs/specs/README.md when the first code cites this plan.
