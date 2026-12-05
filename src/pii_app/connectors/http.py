"""HTTPS for the SaaS connectors (sharepoint.py, salesforce.py, gdrive.py): standard library only.

- Only https endpoints, except 127.0.0.1/localhost for tests (check_endpoint).
- Redirects are never followed: a caller that expects one follows it by hand, so a bearer
  token is only ever sent to the host it was meant for.
- 429 and 503 are retried after Retry-After (capped), up to MAX_ATTEMPTS, then HttpStatus.
- A body is read up to MAX_BYTES + 1, so a caller can tell one over the extraction limit;
  stream() gives a whole body a block at a time, for the encrypted spool (gap T116).
- Errors are HttpStatus with the status only (0: unreachable), never a URL or a body.
"""

import http.client
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from typing import Any, cast

from ..extract.core import MAX_BYTES, READ_BLOCK
from .base import SourceError

MAX_ATTEMPTS = 5
MAX_RETRY_AFTER_SECONDS = 60
LOCAL_HOSTS = ("127.0.0.1", "localhost")


class HttpStatus(Exception):
    """An HTTP error by status (0: the host could not be reached), with its headers."""

    def __init__(self, status: int, headers: Any = None):
        self.status, self.headers = status, headers or {}
        super().__init__(status)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any,
                         newurl: str) -> None:
        return None  # surfaced as HttpStatus 30x; followed by hand without the token


def check_endpoint(url: str, code: str) -> str:
    """The URL without a trailing slash, or SourceError(code) when it is not https."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in LOCAL_HOSTS):
        return url.rstrip("/")
    raise SourceError(code)


class Http:
    """One connector's HTTP client. stats["throttled_retries"] counts the retries."""

    def __init__(self, stats: dict[str, int], sleep: Callable[[float], None] | None = None):
        self.stats = stats
        self.stats.setdefault("throttled_retries", 0)
        self.sleep = sleep or (lambda seconds: time.sleep(seconds))
        self._opener = urllib.request.build_opener(_NoRedirect)

    def send(self, request: urllib.request.Request) -> bytes:
        """The body, retrying throttling. Raises HttpStatus for other HTTP errors."""
        response = self._open(request)
        try:
            with response:
                data = cast(bytes, response.read(MAX_BYTES + 1))
                if len(data) <= MAX_BYTES and response.length:  # ended short (gap T116)
                    raise HttpStatus(0)
                return data
        except (urllib.error.URLError, TimeoutError, OSError):
            raise HttpStatus(0) from None

    def stream(self, request: urllib.request.Request) -> Iterator[bytes]:
        """gap T116: the whole body a block at a time. Throttling is retried only before the
        body starts; a body that breaks off is HttpStatus(0), never a shorter file."""
        response = self._open(request)
        try:
            with response:
                while chunk := response.read(READ_BLOCK):
                    yield cast(bytes, chunk)
                if response.length:  # read(n) ends quietly short of Content-Length: refused here
                    raise HttpStatus(0)
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException):
            raise HttpStatus(0) from None

    def _open(self, request: urllib.request.Request) -> Any:
        for attempt in range(MAX_ATTEMPTS):
            try:
                return self._opener.open(request, timeout=60)
            except urllib.error.HTTPError as exc:
                if exc.code in (429, 503) and attempt < MAX_ATTEMPTS - 1:
                    try:
                        wait = float(exc.headers.get("Retry-After", "5"))
                    except ValueError:
                        wait = 5.0
                    self.stats["throttled_retries"] += 1
                    self.sleep(min(max(wait, 0.0), MAX_RETRY_AFTER_SECONDS))
                    continue
                raise HttpStatus(exc.code, exc.headers) from None
            except (urllib.error.URLError, TimeoutError, OSError):
                raise HttpStatus(0) from None
        raise HttpStatus(429)


def capped(chunks: Iterator[bytes]) -> bytes:
    """At most MAX_BYTES + 1 bytes of a stream, which is then closed: one byte past the limit
    lets a caller tell a body over the extraction limit (gap T116: read() as a capped stream())."""
    data = bytearray()
    try:
        for chunk in chunks:
            data += chunk
            if len(data) > MAX_BYTES:
                break
    finally:
        close = getattr(chunks, "close", None)
        if close is not None:
            close()
    return bytes(data[:MAX_BYTES + 1])
