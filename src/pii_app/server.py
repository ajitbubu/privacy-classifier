"""Production entry point: the API and the built UI on one origin (serve S1, D2, D3).

    uvicorn pii_app.server:create_app --factory --host 0.0.0.0 --no-access-log \\
        --forwarded-allow-ips <the TLS proxy's address>

TLS ends at a reverse proxy in front (serve D1). Paths:
  /api/...         the API with "/api" removed: what the browser calls, as through the
                   Vite proxy in development
  /v1/..., /health the API as it is, for API-key clients (CLI, scripts)
  anything else    the built UI (PII_UI_DIR); a path without a file extension is one of
                   the app's own pages and gets index.html

Every request must name one of PII_UI_HOSTS in its Host header (DNS rebinding).
PII_UI_API_KEY is refused: adding one person's key for everyone who can reach the
server is a single-user mode of the Vite dev server only (serve D3).
"""

from __future__ import annotations

import os
from pathlib import Path

from starlette.responses import FileResponse, JSONResponse, Response


class ServerConfigError(ValueError):
    """A fixed code: the server's settings are missing or unsafe."""


API_PREFIX = "/api"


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


def create_app():
    """uvicorn --factory: read the settings once, at startup, and fail on a bad one."""
    if os.getenv("PII_UI_API_KEY"):
        raise ServerConfigError("ui_api_key_not_allowed")
    from .api import app as api

    return Server(api, ui_root(os.getenv("PII_UI_DIR")), ui_hosts(os.getenv("PII_UI_HOSTS")))


def _host(scope) -> str | None:
    for name, value in scope.get("headers", ()):
        if name == b"host":
            return value.decode("latin-1").lower()
    return None


class Server:
    """ASGI app: routes each request to the API or to a file of the built UI."""

    def __init__(self, api, root: Path, hosts: frozenset[str]):
        self.api, self.root, self.hosts = api, root, hosts

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":  # the API's startup and shutdown
            return await self.api(scope, receive, send)
        if scope["type"] != "http":
            return await send({"type": "websocket.close", "code": 1008})
        if _host(scope) not in self.hosts:
            return await _refuse(scope, receive, send, 403, "host_not_allowed")
        path = scope["path"]
        if path.startswith(API_PREFIX + "/"):
            raw = scope.get("raw_path") or path.encode()
            inner = dict(scope, path=path[len(API_PREFIX):],
                         raw_path=raw[len(API_PREFIX):] if raw.startswith(b"/api/") else raw)
            return await self.api(inner, receive, send)
        if path.startswith(API_PREFIX):  # "/api", "/apiv1": never the API, never a page
            return await _refuse(scope, receive, send, 404, "not_found")
        if path == "/health" or path.startswith("/v1/"):
            return await self.api(scope, receive, send)
        return await self.static(scope, receive, send)

    async def static(self, scope, receive, send):
        if scope["method"] not in ("GET", "HEAD"):
            return await _refuse(scope, receive, send, 405, "method_not_allowed")
        found = self.file(scope["path"])
        if found is None:
            return await _refuse(scope, receive, send, 404, "not_found")
        # Vite names every built asset by its content hash; index.html names the assets.
        cache = ("public, max-age=31536000, immutable"
                 if found.parent == self.root / "assets" else "no-cache")
        await FileResponse(found, headers={"Cache-Control": cache,
                                           "X-Content-Type-Options": "nosniff"})(
            scope, receive, send)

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


async def _refuse(scope, receive, send, status: int, detail: str):
    response: Response = JSONResponse({"detail": detail}, status_code=status,
                                      headers={"Cache-Control": "no-store"})
    await response(scope, receive, send)
