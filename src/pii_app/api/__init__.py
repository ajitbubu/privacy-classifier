"""The REST API. `pii_app.api:app` is the ASGI app."""

from .routes import app  # noqa: F401  (`uvicorn pii_app.api:app`)
