"""SharePoint Online document libraries through Microsoft Graph (gap T11).

Standard library only (no extra). An Entra ID app registration with the
application permission Sites.Read.All (or Sites.Selected) signs in with the
client-credentials flow; the client secret comes from a secret file.

One asset per file under `folder` in the library `drive`. The change token is
the item's eTag plus size and modification time (gap A8), so unchanged files
are not downloaded.

- Throttling: 429 and 503 are retried after Retry-After, up to MAX_ATTEMPTS, then fail with a
  fixed code; the wait is kept for the tenant and app and one past a minute is deferred, never
  slept (connectors/budget.py, gap T117).
- Downloads: Graph answers /content with a redirect to a pre-authorised URL.
  The redirect is followed by hand, without the bearer token, so the token is
  only ever sent to the Graph host.
- Only https endpoints, except 127.0.0.1/localhost for tests.
- Needs outbound access to login.microsoftonline.com and graph.microsoft.com
  (gap F2): an air-gapped site cannot use it. There, sync or mount the library
  and scan it as a folder (kind: fs).
- Errors carry fixed codes, never tokens, URLs or file names.
"""

import json
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any, cast

from ..extract.core import MAX_BYTES
from .base import AssetReadError, AssetRef, Selection, SourceError, read_secret, replace_secret
from .http import LOCAL_HOSTS, Http, capped, check_endpoint
from .http import HttpStatus as _Status


def _check_endpoint(url: str) -> str:
    return check_endpoint(url, "sharepoint_endpoint_not_https")


class SharePointConnector:
    kind = "sharepoint"
    code = "sharepoint"  # gap T60: the prefix of its error codes (OneDrive's are onedrive_*)

    def __init__(self, *, tenant_id: str, client_id: str, client_secret_secret: str,
                 site_hostname: str, site_path: str, drive: str = "Documents", folder: str = "",
                 refresh_token_secret: str | None = None,
                 include: list[str] | None = None, exclude: list[str] | None = None,
                 graph_url: str = "https://graph.microsoft.com/v1.0",
                 authority: str = "https://login.microsoftonline.com",
                 sleep: Callable[[float], None] | None = None):
        self.tenant_id, self.client_id = tenant_id, client_id
        self.client_secret_secret = client_secret_secret
        # web W43c: a person signed in (delegated permissions): their refresh token, else the
        # app's own client credentials (application permissions)
        self.refresh_token_secret = refresh_token_secret
        self.site_hostname, self.site_path = site_hostname, site_path.strip("/")
        self.drive_name, self.folder = drive, folder.strip("/")
        self.selection = Selection(include, exclude)
        self.graph_url = check_endpoint(graph_url, f"{self.code}_endpoint_not_https")
        self.authority = check_endpoint(authority, f"{self.code}_endpoint_not_https")
        self.stats = {"skipped_unsupported": 0, "throttled_retries": 0}
        self._http = Http(self.stats, sleep)
        self._token: str | None = None
        self._token_until = 0.0  # monotonic time to fetch a new token at
        self._drive_id: str | None = None

    # --- HTTP -----------------------------------------------------------------
    def _send(self, request: urllib.request.Request) -> bytes:
        return self._http.send(request)

    def _token_value(self) -> str:
        if self._token and time.monotonic() < self._token_until:
            return self._token
        secret = read_secret(self.client_secret_secret, f"{self.code}_secret_unreadable")
        grant = {"scope": "https://graph.microsoft.com/.default", "grant_type": "client_credentials"}
        if self.refresh_token_secret is not None:  # web W43c: as the person who signed in
            grant = {"scope": "https://graph.microsoft.com/.default offline_access",
                     "grant_type": "refresh_token", "refresh_token": read_secret(
                         self.refresh_token_secret, f"{self.code}_secret_unreadable")}
        body = urllib.parse.urlencode({
            "client_id": self.client_id, "client_secret": secret, **grant}).encode()
        url = f"{self.authority}/{urllib.parse.quote(self.tenant_id)}/oauth2/v2.0/token"
        try:
            data = json.loads(self._send(urllib.request.Request(url, data=body, method="POST")))
            self._token = data["access_token"]
            if self.refresh_token_secret is not None and isinstance(data.get("refresh_token"), str):
                replace_secret(self.refresh_token_secret, data["refresh_token"])  # web W43d: rotated
            # Fetch a new one five minutes before it expires (tokens last about an hour).
            lifetime = float(data.get("expires_in", 3600))
            self._token_until = time.monotonic() + max(lifetime - 300, 60)
        except _Status as exc:
            raise SourceError(f"{self.code}_unreachable" if exc.status == 0
                              else f"{self.code}_auth_failed") from None
        except (ValueError, KeyError):
            raise SourceError(f"{self.code}_auth_failed") from None
        return self._token

    def _authorized(self, url: str, accept: str | None = None) -> bytes:
        """GET with the bearer token; on 401 (a token revoked or expired early),
        once more with a new token."""
        for attempt in range(2):
            headers = {"Authorization": f"Bearer {self._token_value()}"}
            if accept:
                headers["Accept"] = accept
            try:
                return self._send(urllib.request.Request(url, headers=headers))
            except _Status as exc:
                if exc.status != 401 or attempt:
                    raise
                self._token = None
        raise _Status(401)  # not reached: the second 401 is raised above

    def _get_json(self, url: str) -> dict[str, Any]:
        try:
            return cast(dict[str, Any], json.loads(self._authorized(url, "application/json")))
        except ValueError:
            raise _Status(1) from None  # not JSON (or cut at the size cap)

    # --- listing -----------------------------------------------------------------
    def _drive(self) -> str:
        if self._drive_id:
            return self._drive_id
        site_ref = f"{self.site_hostname}:/{urllib.parse.quote(self.site_path)}" if self.site_path \
            else self.site_hostname
        try:
            site = self._get_json(f"{self.graph_url}/sites/{site_ref}")
            drives = self._get_json(f"{self.graph_url}/sites/{site['id']}/drives")
        except _Status as exc:
            raise SourceError(self._source_code(exc, "sharepoint_site_missing")) from None
        for drive in drives.get("value", []):
            if drive.get("name") == self.drive_name:
                self._drive_id = drive["id"]
                return self._drive_id
        raise SourceError("sharepoint_drive_missing")

    def _source_code(self, exc: _Status, missing: str) -> str:
        return {0: f"{self.code}_unreachable", 401: f"{self.code}_auth_failed",
                403: f"{self.code}_access_denied", 404: missing,
                429: f"{self.code}_throttled"}.get(exc.status, f"{self.code}_list_failed")

    def list_assets(self) -> Iterator[AssetRef]:
        drive = self._drive()
        base = f"{self.graph_url}/drives/{drive}"
        start = (f"{base}/root:/{urllib.parse.quote(self.folder)}:/children" if self.folder
                 else f"{base}/root/children")
        pending = [(start, "")]
        while pending:
            next_url: str | None
            next_url, prefix = pending.pop()
            while next_url:
                url = next_url
                try:
                    page = self._get_json(url)
                except _Status as exc:
                    raise SourceError(self._source_code(exc, f"{self.code}_folder_missing")) from None
                for item in page.get("value", []):
                    relative = f"{prefix}{item['name']}"
                    if "folder" in item:
                        pending.append((f"{base}/items/{item['id']}/children", relative + "/"))
                        continue
                    if "file" not in item or not self.selection.wanted(relative, self.stats):
                        continue
                    modified = item.get("lastModifiedDateTime", "")
                    metadata = {"size_bytes": item.get("size", 0), "item_id": item["id"]}
                    try:
                        metadata["modified_ms"] = int(datetime.fromisoformat(
                            modified.replace("Z", "+00:00")).timestamp() * 1000)
                    except ValueError:
                        pass  # unknown: retention reports clock_unavailable, not 1970
                    yield AssetRef(
                        locator=relative, filename=item["name"],
                        digest=f"{item.get('eTag', '')}:{item.get('size', 0)}:"
                               f"{metadata.get('modified_ms', '')}",
                        metadata=metadata)
                next_url = page.get("@odata.nextLink")
                if next_url and (urllib.parse.urlsplit(
                        check_endpoint(next_url, f"{self.code}_endpoint_not_https")).netloc
                                 != urllib.parse.urlsplit(self.graph_url).netloc):
                    raise SourceError(f"{self.code}_list_failed")  # the token stays on Graph

    # --- reading -----------------------------------------------------------------
    def read(self, ref: AssetRef) -> bytes:
        if ref.metadata.get("size_bytes", 0) > MAX_BYTES:
            raise AssetReadError("file_size_limit")  # not downloaded
        return capped(self.stream(ref))

    def stream(self, ref: AssetRef) -> Iterator[bytes]:
        """The file's bytes a block at a time (gap T116: past MAX_BYTES, for the encrypted spool;
        read() takes at most MAX_BYTES + 1 of them). Graph answers with a redirect to the
        download, which is followed without the token."""
        url = f"{self.graph_url}/drives/{self._drive()}/items/{ref.metadata['item_id']}/content"
        try:
            try:
                yield from self._authorized_stream(url)
                return
            except _Status as exc:
                location = exc.headers.get("Location") if exc.status in (301, 302, 303, 307) else None
                if not location:
                    raise
            if urllib.parse.urlsplit(location).scheme != "https" and \
                    urllib.parse.urlsplit(location).hostname not in LOCAL_HOSTS:
                raise AssetReadError("read_failed")
            yield from self._http.stream(urllib.request.Request(location))  # no token
        except _Status as exc:
            raise AssetReadError({403: "permission_denied", 404: "asset_vanished",
                                  429: "throttled"}.get(exc.status, "read_failed")) from None

    def _authorized_stream(self, url: str) -> Iterator[bytes]:
        """As _authorized, a block at a time: a 401 comes before the body, so it is retried
        once with a new token before anything is given."""
        for attempt in range(2):
            request = urllib.request.Request(
                url, headers={"Authorization": f"Bearer {self._token_value()}"})
            try:
                yield from self._http.stream(request)
                return
            except _Status as exc:
                if exc.status != 401 or attempt:
                    raise
                self._token = None

    def probe(self, ref: AssetRef) -> None:
        self.read(ref)
