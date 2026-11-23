"""Production entry point: the API and the built UI on one origin (serve S1, D2, D3).

    uvicorn pii_app.server:create_app --factory --host 0.0.0.0 --no-access-log \\
        --forwarded-allow-ips <the TLS proxy's address>

TLS ends at a reverse proxy in front (serve D1), which sets X-Forwarded-Proto: uvicorn
believes it only from --forwarded-allow-ips. Or uvicorn ends it itself (--ssl-certfile,
--ssl-keyfile). A request that did not arrive over https is refused (https_required),
so a session cookie is always marked Secure, and every response carries HSTS (serve S3).
PII_UI_ALLOW_HTTP=1 accepts plain http, for a trial on one machine only. Every response
also carries the headers of SECURITY_HEADERS (serve S4): the page runs only the app's
own scripts, and no other site may frame it. API responses are never cached. Paths:
  /api/...         the API with "/api" removed: what the browser calls, as through the
                   Vite proxy in development
  /v1/..., /health the API as it is, for API-key clients (CLI, scripts)
  anything else    the built UI (PII_UI_DIR); a path without a file extension is one of
                   the app's own pages and gets index.html

Every request must name one of PII_UI_HOSTS in its Host header (DNS rebinding).
/api requests also pass the browser checks of the Vite proxy (check_ui_request, serve
S2; web/src/proxyGuard.ts), and any X-API-Key they carry is dropped: a browser is
known by its session cookie. PII_UI_API_KEY is refused: adding one person's key for
everyone who can reach the server is a single-user mode of the Vite dev server only
(serve D3).
"""

from __future__ import annotations

import os
from collections.abc import Collection
from pathlib import Path

from starlette.responses import FileResponse, JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class ServerConfigError(ValueError):
    """A fixed code: the server's settings are missing or unsafe."""


API_PREFIX = "/api"
# A year; not includeSubDomains: other hosts of the customer's domain are not ours to set.
HSTS = (b"strict-transport-security", b"max-age=31536000")
# serve S4. Scripts only from our own files: the build has no inline script
# (scripts/check-bundle.mjs). Styles also inline: the design system (web/src/ds/bundle.js)
# adds its <style> elements at runtime; a style cannot run code. No framing (clickjacking),
# no <base> or plugins, forms post only to us, fetch only to us. Images also from blob: URLs:
# the page view (web W40) shows page pictures our own script made from a fetched response, so
# they are never at a URL a browser cache or another tab could load again.
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' blob:; font-src 'self'; connect-src 'self'; object-src 'none'; "
       "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
SECURITY_HEADERS = [
    (b"content-security-policy", CSP.encode()),
    (b"x-frame-options", b"DENY"),  # frame-ancestors, for browsers without CSP 2
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
]
NO_STORE = (b"cache-control", b"no-store")
SAFE_METHODS = frozenset({"GET", "HEAD"})
CSRF_HEADER = "x-pii-csrf"


def api_path(path: str) -> str | None:
    """"api" for a path the API serves to the browser, "refuse" for one that only
    looks like it ("/api", "/apiv1"), None for the UI's files. As apiPath in
    proxyGuard.ts (serve S2)."""
    if not path.startswith(API_PREFIX):
        return None
    return "api" if path.startswith(API_PREFIX + "/") else "refuse"


def check_ui_request(method: str, headers: dict[str, str], hosts: Collection[str],
                     scheme: str) -> str | None:
    """A fixed error code, or None when a browser request to /api may proceed. As
    checkUiRequest in proxyGuard.ts, with the scheme of this server (serve S2):
    - Host must be ours (DNS rebinding);
    - Sec-Fetch-Site "cross-site" is refused;
    - an Origin, when sent, must be ours;
    - writes (anything but GET/HEAD) need our Origin and X-PII-CSRF: 1, which a
      cross-site page cannot send without a preflight nobody answers."""
    host = headers.get("host")
    if not host or host not in hosts:
        return "host_not_allowed"
    if headers.get("sec-fetch-site") == "cross-site":
        return "cross_site_request"
    origin = headers.get("origin")
    if origin is not None and origin not in {f"{scheme}://{h}" for h in hosts}:
        return "origin_not_allowed"
    if method.upper() in SAFE_METHODS:
        return None
    if origin is None:
        return "origin_required"
    if headers.get(CSRF_HEADER) != "1":
        return "csrf_header_required"
    return None


def ui_root(value: str | None) -> Path:
    if not value:
        raise ServerConfigError("ui_dir_missing")
    root = Path(value).resolve()
    index = root / "index.html"
    if not index.is_file() or index.is_symlink():
        raise ServerConfigError("ui_dir_without_index")
    return root


def ui_hosts(value: str | None) -> frozenset[str]:
    hosts = frozenset(h.strip().lower() for h in (value or "").split(",") if h.strip())
    if not hosts:
        raise ServerConfigError("ui_hosts_missing")
    return hosts


def create_app() -> Server:
    """uvicorn --factory: read the settings once, at startup, and fail on a bad one."""
    if os.getenv("PII_UI_API_KEY"):
        raise ServerConfigError("ui_api_key_not_allowed")
    from .api.routes import app as api

    return Server(api, ui_root(os.getenv("PII_UI_DIR")), ui_hosts(os.getenv("PII_UI_HOSTS")),
                  allow_http=os.getenv("PII_UI_ALLOW_HTTP") == "1")


def _headers(scope: Scope) -> dict[str, str]:
    """Each header's first value, as the Vite guard reads them; the host lower-cased."""
    found: dict[str, str] = {}
    for name, value in scope.get("headers", ()):
        found.setdefault(name.decode("latin-1").lower(), value.decode("latin-1"))
    if "host" in found:
        found["host"] = found["host"].lower()
    return found


class Server:
    """ASGI app: routes each request to the API or to a file of the built UI."""

    def __init__(self, api: ASGIApp, root: Path, hosts: frozenset[str],
                 allow_http: bool = False):
        self.api, self.root, self.hosts, self.allow_http = api, root, hosts, allow_http

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":  # the API's startup and shutdown
            return await self.api(scope, receive, send)
        if scope["type"] != "http":
            return await send({"type": "websocket.close", "code": 1008})
        scheme = scope.get("scheme", "http")
        send = _setting(send, [*SECURITY_HEADERS, *([HSTS] if scheme == "https" else [])])
        headers = _headers(scope)
        if headers.get("host") not in self.hosts:
            return await _refuse(scope, receive, send, 403, "host_not_allowed")
        if scheme != "https" and not self.allow_http:
            return await _refuse(scope, receive, send, 403, "https_required")
        path = scope["path"]
        kind = api_path(path)
        if kind == "api":
            error = check_ui_request(scope["method"], headers, self.hosts, scheme)
            if error is not None:
                return await _refuse(scope, receive, send, 403, error)
            raw = scope.get("raw_path") or path.encode()
            inner = dict(
                scope, path=path[len(API_PREFIX):],
                raw_path=raw[len(API_PREFIX):] if raw.startswith(b"/api/") else raw,
                headers=[(n, v) for n, v in scope["headers"] if n.lower() != b"x-api-key"])
            return await self.api(inner, receive, _setting(send, [NO_STORE]))
        if kind == "refuse":  # "/api", "/apiv1": never the API, never a page
            return await _refuse(scope, receive, send, 404, "not_found")
        if path == "/health" or path.startswith("/v1/"):
            return await self.api(scope, receive, _setting(send, [NO_STORE]))
        return await self.static(scope, receive, send)

    async def static(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["method"] not in ("GET", "HEAD"):
            return await _refuse(scope, receive, send, 405, "method_not_allowed")
        found = self.file(scope["path"])
        if found is None:
            return await _refuse(scope, receive, send, 404, "not_found")
        # Vite names every built asset by its content hash; index.html names the assets.
        cache = ("public, max-age=31536000, immutable"
                 if found.parent == self.root / "assets" else "no-cache")
        await FileResponse(found, headers={"Cache-Control": cache})(scope, receive, send)

    def file(self, path: str) -> Path | None:
        """The UI file for a path, index.html for one of the app's pages, or None.
        Never a hidden file, a file outside the UI folder, or anything reached through a
        symbolic link."""
        parts = [p for p in path.split("/") if p]
        if any(p.startswith(".") or "\\" in p or "\x00" in p for p in parts):
            return None
        if not parts:
            return self.root / "index.html"
        candidate = self.root
        for part in parts:
            candidate = candidate / part
            if candidate.is_symlink():
                return None
        if candidate.is_file():
            return candidate
        if "." not in parts[-1] and not candidate.exists():
            return self.root / "index.html"
        return None


def _setting(send: Send, fixed: list[tuple[bytes, bytes]]) -> Send:
    """send, with these headers set on the response's start, replacing any of the same
    name the inner app set: one value each, ours."""
    names = {name for name, _ in fixed}

    async def wrapped(message: Message) -> None:
        if message["type"] == "http.response.start":
            kept = [(n, v) for n, v in message.get("headers", ()) if n.lower() not in names]
            message = {**message, "headers": [*kept, *fixed]}
        await send(message)
    return wrapped


async def _refuse(scope: Scope, receive: Receive, send: Send, status: int, detail: str) -> None:
    response: Response = JSONResponse({"detail": detail}, status_code=status,
                                      headers={"Cache-Control": "no-store"})
    await response(scope, receive, send)
