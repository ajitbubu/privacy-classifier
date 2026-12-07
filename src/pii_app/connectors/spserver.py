"""SharePoint Server (on-premises) through its REST API, signed in with NTLM (gap T64).

A document library of one site, its folders and files, read as a SharePoint Online library is
(connectors/sharepoint.py) but from the farm's own REST API (/_api/web), so it works on
SharePoint Server 2013, 2016, 2019 and Subscription Edition, with no internet access.

- Sign-in: NTLM with a service account's user name and password (user decision 2026-11-23;
  requests-ntlm on pyspnego, the `spserver` extra). No Kerberos. The account needs Read on the
  library, and nothing more.
- https only (127.0.0.1 and localhost excepted, for tests): NTLM sends a hash an attacker
  could relay or crack, so never over plain http. The certificate is checked against the
  system's authorities, or `tls_ca`; `tls_verify: false` turns that off for a self-signed
  certificate on a network you control.
- No redirect is followed (NTLM would answer it); proxies, .netrc and other environment
  settings are ignored.
- Unchanged files (ETag and size) are skipped; a file over the extraction limit is refused
  without being downloaded. The library's own Forms folder is not listed.
- Error codes are spserver_*. Paths and names are masked before they are stored: nothing
  but the (masked) locator holds one, so a file's server path is rebuilt from the library and
  the raw locator when it is read, never kept in the asset's metadata (review of gap T64).
- A listing's continuation links (d.__next) are followed, on the site's own host only.
"""

import json
import time
import urllib.parse
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any

from ..extract.core import MAX_BYTES, READ_BLOCK
from . import budget
from .base import AssetReadError, AssetRef, Selection, SourceError, read_secret
from .http import capped, check_endpoint

MAX_ATTEMPTS = 5
ACCEPT = "application/json;odata=verbose"  # SharePoint 2013 and later answer it


class _Status(Exception):
    def __init__(self, status: int):
        self.status = status
        super().__init__(status)


def _server_relative(path: str) -> str:
    """A server-relative path inside GetFolderByServerRelativeUrl('...'): quotes doubled,
    then URL-encoded; never a value of the query string."""
    return urllib.parse.quote(path.replace("'", "''"), safe="/")


class SharePointServerConnector:
    kind = "spserver"
    code = "spserver"

    def __init__(self, *, site_url: str, username: str, password_secret: str,
                 library: str = "Shared Documents", folder: str = "",
                 include: list[str] | None = None, exclude: list[str] | None = None,
                 tls_verify: bool = True, tls_ca: str | None = None,
                 sleep: Callable[[float], None] | None = None):
        self.site_url = check_endpoint(site_url, "spserver_endpoint_not_https")
        self.username, self.password_secret = username, password_secret
        site_path = urllib.parse.urlsplit(self.site_url).path.rstrip("/")
        self.library_root = f"{site_path}/{library.strip('/')}"
        self.start = f"{self.library_root}/{folder.strip('/')}" if folder.strip("/") else self.library_root
        self.selection = Selection(include, exclude)
        self.verify: bool | str = tls_ca or tls_verify
        self.sleep = sleep or time.sleep
        self.stats = {"skipped_unsupported": 0, "throttled_retries": 0, "folders": 0}
        self._session: Any = None

    # --- HTTP -------------------------------------------------------------------------
    def _client(self) -> Any:
        if self._session is not None:
            return self._session
        try:
            import requests
            from requests_ntlm import HttpNtlmAuth
        except ImportError:
            raise SourceError("spserver_extra_missing") from None
        password = read_secret(self.password_secret, "spserver_secret_unreadable")
        session = requests.Session()
        session.trust_env = False  # no proxy, .netrc or CA settings from the environment
        session.auth = HttpNtlmAuth(self.username, password)
        session.verify = self.verify
        session.headers.update({"Accept": ACCEPT})
        self._session = session
        return session

    def close(self) -> None:
        if self._session is not None:
            self._session.close()
            self._session = None

    def _get(self, url: str) -> bytes:
        """The body (at most MAX_BYTES + 1), retrying throttling; _Status on another error
        (0: unreachable), SourceError(spserver_tls_failed) on a certificate it cannot trust."""
        return capped(self._get_stream(url))

    def _get_stream(self, url: str) -> Iterator[bytes]:
        """As _get, the whole body a block at a time (gap T116); throttling is retried only
        before the body starts, and a body that breaks off is _Status(0)."""
        import requests
        import urllib3

        session = self._client()
        host = urllib.parse.urlsplit(url).netloc
        for attempt in range(MAX_ATTEMPTS):
            try:
                budget.wait_turn(host, self.sleep)  # gap T117: the farm's time, for every worker
            except budget.Deferred:
                raise _Status(429) from None
            try:
                with session.get(url, stream=True, allow_redirects=False, timeout=60) as response:
                    if response.status_code in (429, 503):
                        try:  # kept for every worker, the last answer too (gap T117)
                            wait = budget.throttle_wait(
                                host, response.headers.get("Retry-After"), attempt)
                        except budget.Deferred:
                            raise _Status(429) from None
                        if attempt < MAX_ATTEMPTS - 1:
                            self.stats["throttled_retries"] += 1
                            self.sleep(wait)
                            continue
                    if response.status_code != 200:
                        raise _Status(response.status_code)
                    while chunk := response.raw.read(READ_BLOCK, decode_content=True):
                        yield bytes(chunk)
                    return
            except requests.exceptions.SSLError:
                raise SourceError("spserver_tls_failed") from None
            except (requests.exceptions.RequestException, urllib3.exceptions.HTTPError, OSError):
                raise _Status(0) from None
        raise _Status(429)

    def _results(self, url: str) -> list[dict[str, Any]]:
        """Every row of a listing, its continuation pages (d.__next) followed on this site's
        host only: the NTLM session goes nowhere else."""
        rows: list[dict[str, Any]] = []
        site = urllib.parse.urlsplit(self.site_url)
        next_url: str | None = url
        while next_url:
            try:
                data = json.loads(self._get(next_url))
                results = data["d"]["results"]
                next_url = data["d"].get("__next")
            except (ValueError, KeyError, TypeError, AttributeError):
                raise _Status(1) from None  # not the REST API's answer
            rows.extend(r for r in results if isinstance(r, dict))
            if next_url is not None:
                after = urllib.parse.urlsplit(str(next_url))
                if (after.scheme, after.netloc) != (site.scheme, site.netloc):
                    raise _Status(1)  # a continuation elsewhere is never followed
                next_url = str(next_url)
        return rows

    def _code(self, exc: _Status, missing: str) -> str:
        return {0: "spserver_unreachable", 401: "spserver_auth_failed",
                403: "spserver_access_denied", 404: missing,
                429: "spserver_throttled"}.get(exc.status, "spserver_list_failed")

    # --- listing ------------------------------------------------------------------------
    def _folder(self, path: str, what: str, select: str) -> list[dict[str, Any]]:
        url = (f"{self.site_url}/_api/web/GetFolderByServerRelativeUrl('{_server_relative(path)}')"
               f"/{what}?$select={select}")
        try:
            return self._results(url)
        except _Status as exc:
            missing = "spserver_library_missing" if path == self.library_root else "spserver_folder_missing"
            raise SourceError(self._code(exc, missing)) from None

    def list_assets(self) -> Iterator[AssetRef]:
        pending = [self.start]
        while pending:
            path = pending.pop()
            self.stats["folders"] += 1
            for item in self._folder(path, "Files", "Name,ServerRelativeUrl,Length,TimeLastModified,ETag"):
                server_path = str(item.get("ServerRelativeUrl", ""))
                if not server_path.startswith(self.library_root + "/"):
                    continue  # never outside the library
                relative = server_path[len(self.library_root) + 1:]
                if not self.selection.wanted(relative, self.stats):
                    continue
                size = int(item.get("Length") or 0)
                metadata: dict[str, Any] = {"size_bytes": size}  # never a path (stored as is)
                try:
                    metadata["modified_ms"] = int(datetime.fromisoformat(
                        str(item.get("TimeLastModified", "")).replace("Z", "+00:00")).timestamp() * 1000)
                except ValueError:
                    pass  # unknown: retention reports clock_unavailable, not 1970
                yield AssetRef(locator=relative, filename=str(item.get("Name", "")),
                               digest=f"{item.get('ETag', '')}:{size}", metadata=metadata)
            for item in self._folder(path, "Folders", "Name,ServerRelativeUrl"):
                child = str(item.get("ServerRelativeUrl", ""))
                if not child.startswith(self.library_root + "/"):
                    continue
                if child == f"{self.library_root}/Forms":
                    continue  # the library's own views and templates
                pending.append(child)

    def refs_for(self, locators: list[str]) -> list[AssetRef]:
        raise SourceError("watch_not_supported")

    # --- reading ------------------------------------------------------------------------
    def read(self, ref: AssetRef) -> bytes:
        if ref.metadata.get("size_bytes", 0) > MAX_BYTES:
            raise AssetReadError("file_size_limit")  # not downloaded
        server_path = f"{self.library_root}/{ref.locator}"  # the raw locator, in memory only
        url = (f"{self.site_url}/_api/web/GetFileByServerRelativeUrl("
               f"'{_server_relative(server_path)}')/$value")
        try:
            data = self._get(url)
        except _Status as exc:
            raise AssetReadError({403: "permission_denied", 404: "asset_vanished",
                                  429: "throttled"}.get(exc.status, "read_failed")) from None
        if len(data) > MAX_BYTES:
            raise AssetReadError("file_size_limit")  # grew since it was listed; never cut
        return data

    def stream(self, ref: AssetRef) -> Iterator[bytes]:
        """gap T116: a file past MAX_BYTES a block at a time, for the encrypted spool, which
        fails it if its size changed since it was listed."""
        server_path = f"{self.library_root}/{ref.locator}"  # the raw locator, in memory only
        url = (f"{self.site_url}/_api/web/GetFileByServerRelativeUrl("
               f"'{_server_relative(server_path)}')/$value")
        try:
            yield from self._get_stream(url)
        except _Status as exc:
            raise AssetReadError({403: "permission_denied", 404: "asset_vanished",
                                  429: "throttled"}.get(exc.status, "read_failed")) from None

    def probe(self, ref: AssetRef) -> None:
        self.read(ref)
