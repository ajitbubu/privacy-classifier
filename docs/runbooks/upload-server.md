# Runbook: the upload product's server (UI and API over https)

For operators of `pii_app.server` (deploy/compose.upload.yaml, or uvicorn directly).
Plan: [docs/plans/2026-11-17-tls-ui-serving-plan.md](../plans/2026-11-17-tls-ui-serving-plan.md).

Every refusal is a fixed code in a JSON body, `{"detail": "<code>"}`, never a value, a
file name or a key. Logs never hold them either: the server runs with `--no-access-log`.

## It does not start

The server reads its settings once, at startup, and stops on a bad one.

| Error | Cause | Fix |
|---|---|---|
| `ui_hosts_missing` | `PII_UI_HOSTS` is empty | The names people open, comma-separated, with the port unless 443: `scan.example.com` or `scan.example.com:8443` |
| `ui_dir_missing` | `PII_UI_DIR` is empty | The image sets it (`/opt/pii-ui`). Outside the image: the folder `npm run build` wrote (`web/dist`) |
| `ui_dir_without_index` | That folder has no `index.html`, or it is a symbolic link | Build the UI again; copy the folder, not a link |
| `ui_api_key_not_allowed` | `PII_UI_API_KEY` is set | Remove it. It makes everyone who reaches the server act as one person: a mode of the Vite dev server on one person's machine only |
| `storage_key_insecure` | The storage key is readable by others | `chown 10001 secrets/storage.key && chmod 0400 secrets/storage.key` |
| `api_keys_role_missing` | Some keys in `api-keys.json` have a role and some do not | Give every key a role (README "Named keys and roles") |
| uvicorn: `No such file` for the certificate | `secrets/tls.crt` or `tls.key` is missing | Provide both, readable by uid 10001 |

`docker compose -f compose.upload.yaml logs api` shows which.

## The browser shows an error instead of the app

| You see | Cause | Fix |
|---|---|---|
| `{"detail": "host_not_allowed"}` | The name in the address bar (with its port) is not in `PII_UI_HOSTS`, or the proxy in front changed the Host header | Add the name; in nginx keep `proxy_set_header Host $http_host` (deploy/proxy/nginx.conf). This check stops DNS rebinding: do not add names nobody uses |
| `{"detail": "https_required"}` | The request reached the server as plain http | Use `https://`. Behind a proxy that forwards plain http: it must set `X-Forwarded-Proto: https`, and the server must trust it (`--forwarded-allow-ips` / `PII_FORWARDED_ALLOW_IPS`). The compose file forwards over https, which needs neither |
| The browser will not open the site at all after a certificate problem | HSTS: once the browser has seen the site over https, it refuses plain http and certificate errors for a year | Fix the certificate; nothing is wrong with the server |
| A blank or unstyled page | Something the page loads was blocked by the CSP, which allows only the app's own files. The app itself needs nothing else (checked in CI by web/e2e/production.spec.ts) | The browser console names what was blocked: often a browser extension, or a proxy that injects script into pages |

## Sign-in and actions fail

| You see | Cause | Fix |
|---|---|---|
| `That key wasn't recognised` | The key is not in `api-keys.json`, or the file changed without a restart | Check the SHA-256 entry; restart `api` |
| Sign-in answers `429` for everyone | Ten wrong keys in a minute from one address. Behind a proxy that the server does not trust, every person has the proxy's address, so one person's mistakes pause everyone | Set `PII_FORWARDED_ALLOW_IPS` to the proxy's address as the API sees it (in compose, the `web` network's subnet works). Never `*` while people can reach port 8443 directly |
| `origin_not_allowed`, `origin_required`, `csrf_header_required`, `cross_site_request` | A write that did not come from the app's own pages, or a proxy that rewrote `Origin` | Have the proxy pass `Origin` unchanged. Scripts use `/v1/...` with `X-API-Key`, not `/api/...` |
| `session_csrf_required` | A write with the session cookie but not the session's own CSRF value | Reload the page; the app sends it on every write |
| `401` on `/api/...` with an `X-API-Key` header | On `/api`, a caller is known by its session; the key header is dropped | Scripts call `/v1/...` with the key |

## Confirm the fix

```bash
curl -sS -D - -o /dev/null https://scan.example.com/              # 200, with HSTS and the CSP
curl -sS https://scan.example.com/health                           # {"status":"ok",...}
curl -sS -H "X-API-Key: $KEY" https://scan.example.com/v1/catalog  # 200 for a script
```

`deploy/smoke.sh` runs the whole stack from the image, with both proxy examples in front,
and signs in through each.
