"""Google Drive files through the Drive API v3 (gap T55). Standard library and the
`cryptography` core dependency only (no extra).

A service account signs in: its JSON key comes from a secret file, and the token request is
a JWT signed here (RS256) for the read-only Drive scope. With `subject` set, the account acts
as that user (domain-wide delegation, granted by a Workspace admin); without it, it sees what
was shared with the service account itself.

One asset per file under `folder_id` (default: the account's My Drive root), or under a
shared drive's root with `drive_id`, subfolders included.

- Google Docs, Sheets and Slides are exported (DOCX, XLSX, PDF); other Google types (Forms,
  Drawings, Sites...) are counted as unsupported. Shortcuts are never followed, as links are
  not in a folder (connectors/fs.py).
- The change token is the file's md5 and size, or a Google file's version and modified time,
  so unchanged files are not downloaded again.
- Drive allows "/" in a name and two files with one name in one folder: "/" becomes "_", and
  a second file of the same name gets "~" and the start of its id before its extension.
- Ids from the API go into a query only when they are ids (letters, digits, "-" and "_").
- The token goes only to the token and API hosts (connectors/http.py: https only, redirects
  never followed, 429/503 retried). Needs outbound access to Google (no air gap).
- Errors carry fixed codes, never tokens, keys, file names or ids.
"""

import base64
import json
import re
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any, cast

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from ..extract.core import MAX_BYTES
from .base import AssetReadError, AssetRef, Selection, SourceError, read_secret, replace_secret
from .http import Http, HttpStatus, capped, check_endpoint

SCOPE = "https://www.googleapis.com/auth/drive.readonly"
FOLDER = "application/vnd.google-apps.folder"
SHORTCUT = "application/vnd.google-apps.shortcut"
GOOGLE_TYPES = "application/vnd.google-apps."
# Google's own files, exported to a format the extractors read.
EXPORTS = {
    "application/vnd.google-apps.document":
        ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".docx"),
    "application/vnd.google-apps.spreadsheet":
        ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xlsx"),
    "application/vnd.google-apps.presentation": ("application/pdf", ".pdf"),
}
FILE_ID = re.compile(r"^[A-Za-z0-9_-]{1,200}$")
FIELDS = "nextPageToken, files(id, name, mimeType, size, md5Checksum, modifiedTime, version)"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def signed_assertion(key: dict[str, Any], token_url: str, subject: str | None,
                     now: int, *, scope: str = SCOPE,
                     invalid: str = "gdrive_credentials_invalid") -> str:
    """The JWT a service account exchanges for an access token (RS256), for the given scopes
    (space-separated; gap T101: Firebase asks for its own)."""
    try:
        private = serialization.load_pem_private_key(str(key["private_key"]).encode(), None)
        if not isinstance(private, rsa.RSAPrivateKey):
            raise ValueError("not an RSA key")
        header = {"alg": "RS256", "typ": "JWT", "kid": str(key.get("private_key_id", ""))}
        claims: dict[str, Any] = {"iss": str(key["client_email"]), "scope": scope,
                                  "aud": token_url, "iat": now, "exp": now + 3600}
    except (KeyError, ValueError, TypeError, UnsupportedAlgorithm):
        raise SourceError(invalid) from None
    if subject:
        claims["sub"] = subject
    unsigned = (_b64(json.dumps(header, separators=(",", ":")).encode()) + "."
                + _b64(json.dumps(claims, separators=(",", ":")).encode()))
    signature = private.sign(unsigned.encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{unsigned}.{_b64(signature)}"


class GoogleDriveConnector:
    kind = "gdrive"

    def __init__(self, *, credentials_secret: str | None = None, folder_id: str = "root",
                 drive_id: str | None = None, subject: str | None = None,
                 client_id: str | None = None, client_secret_secret: str | None = None,
                 refresh_token_secret: str | None = None,
                 include: list[str] | None = None, exclude: list[str] | None = None,
                 api_url: str = "https://www.googleapis.com",
                 token_url: str = "https://oauth2.googleapis.com/token",
                 sleep: Callable[[float], None] | None = None):
        self.credentials_secret = credentials_secret
        # web W43c: a person signed in (an OAuth client): their refresh token, instead of a
        # service account's key
        self.client_id, self.client_secret_secret = client_id, client_secret_secret
        self.refresh_token_secret = refresh_token_secret
        self.folder_id = drive_id if drive_id and folder_id == "root" else folder_id
        self.drive_id, self.subject = drive_id, subject
        self.selection = Selection(include, exclude)
        self.api_url = check_endpoint(api_url, "gdrive_endpoint_not_https")
        self.token_url = check_endpoint(token_url, "gdrive_endpoint_not_https")
        self.stats = {"skipped_unsupported": 0, "shortcuts_skipped": 0, "throttled_retries": 0}
        self._http = Http(self.stats, sleep)
        self._token: str | None = None
        self._token_until = 0.0  # monotonic time to fetch a new token at

    # --- HTTP -------------------------------------------------------------------------
    def _token_value(self) -> str:
        if self._token and time.monotonic() < self._token_until:
            return self._token
        body = urllib.parse.urlencode(self._grant()).encode()
        try:
            data = json.loads(self._http.send(urllib.request.Request(
                self.token_url, data=body, method="POST")))
            self._token = str(data["access_token"])
            if self.refresh_token_secret is not None and isinstance(data.get("refresh_token"), str):
                replace_secret(self.refresh_token_secret, data["refresh_token"])  # web W43d: rotated
            lifetime = float(data.get("expires_in", 3600))
        except HttpStatus as exc:
            raise SourceError("gdrive_unreachable" if exc.status == 0
                              else "gdrive_auth_failed") from None
        except (ValueError, KeyError, TypeError):
            raise SourceError("gdrive_auth_failed") from None
        # A new one five minutes before it expires (tokens last about an hour).
        self._token_until = time.monotonic() + max(lifetime - 300, 60)
        return self._token

    def _grant(self) -> dict[str, str]:
        if self.refresh_token_secret is not None:  # web W43c: as the person who signed in
            if not self.client_id or self.client_secret_secret is None:
                raise SourceError("gdrive_credentials_invalid")
            return {"grant_type": "refresh_token", "client_id": self.client_id,
                    "client_secret": read_secret(self.client_secret_secret,
                                                 "gdrive_credentials_unreadable"),
                    "refresh_token": read_secret(self.refresh_token_secret,
                                                 "gdrive_credentials_unreadable")}
        if self.credentials_secret is None:
            raise SourceError("gdrive_credentials_invalid")
        raw = read_secret(self.credentials_secret, "gdrive_credentials_unreadable")
        try:
            key = json.loads(raw)
        except ValueError:
            raise SourceError("gdrive_credentials_invalid") from None
        if not isinstance(key, dict):
            raise SourceError("gdrive_credentials_invalid")
        assertion = signed_assertion(key, self.token_url, self.subject, int(time.time()))
        return {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion}

    def _get(self, path: str, params: dict[str, str]) -> bytes:
        """GET an API path with the bearer token (at most MAX_BYTES + 1 bytes); on 401 (a token
        revoked or expired early), once more with a new token."""
        return capped(self._get_stream(path, params))

    def _get_stream(self, path: str, params: dict[str, str]) -> Iterator[bytes]:
        """As _get, the whole body a block at a time (gap T116); a 401 comes before the body."""
        url = f"{self.api_url}{path}?{urllib.parse.urlencode(params)}"
        for attempt in range(2):
            request = urllib.request.Request(
                url, headers={"Authorization": f"Bearer {self._token_value()}"})
            try:
                yield from self._http.stream(request)
                return
            except HttpStatus as exc:
                if exc.status != 401 or attempt:
                    raise
                self._token = None

    def _drive_params(self) -> dict[str, str]:
        params = {"supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
        if self.drive_id:
            params.update(corpora="drive", driveId=self.drive_id)
        return params

    # --- listing ----------------------------------------------------------------------
    def _children(self, folder: str) -> list[dict[str, Any]]:
        """Every item directly in a folder, in a stable order (name, then id)."""
        params = {"q": f"'{folder}' in parents and trashed = false", "fields": FIELDS,
                  "pageSize": "1000", **self._drive_params()}
        items: list[dict[str, Any]] = []
        while True:
            try:
                page = cast(dict[str, Any], json.loads(self._get("/drive/v3/files", params)))
            except HttpStatus as exc:
                raise SourceError(_source_code(exc)) from None
            except ValueError:
                raise SourceError("gdrive_list_failed") from None
            items.extend(page.get("files") or [])
            following = page.get("nextPageToken")
            if not following:
                return sorted(items, key=lambda item: (str(item.get("name", "")),
                                                       str(item.get("id", ""))))
            params = {**params, "pageToken": str(following)}

    def list_assets(self) -> Iterator[AssetRef]:
        if not FILE_ID.match(self.folder_id):
            raise SourceError("gdrive_folder_missing")
        pending, seen_folders = [(self.folder_id, "")], {self.folder_id}
        while pending:
            folder, prefix = pending.pop()
            taken: set[str] = set()
            for item in self._children(folder):
                item_id, mime = str(item.get("id", "")), str(item.get("mimeType", ""))
                if not FILE_ID.match(item_id):
                    self.stats["skipped_unsupported"] += 1  # never put into a query or a path
                    continue
                name = str(item.get("name", "")).replace("/", "_") or item_id
                if mime == FOLDER:
                    if item_id not in seen_folders:  # a folder can have several parents
                        seen_folders.add(item_id)
                        pending.append((item_id, f"{prefix}{_unique(name, item_id, taken)}/"))
                    continue
                if mime == SHORTCUT:
                    self.stats["shortcuts_skipped"] += 1
                    continue
                export = EXPORTS.get(mime)
                if export is None and mime.startswith(GOOGLE_TYPES):
                    self.stats["skipped_unsupported"] += 1  # Forms, Drawings, Sites...
                    continue
                if export and not name.lower().endswith(export[1]):
                    name += export[1]
                relative = f"{prefix}{_unique(name, item_id, taken)}"
                if not self.selection.wanted(relative, self.stats):
                    continue
                yield self._ref(relative, item, export)

    @staticmethod
    def _ref(relative: str, item: dict[str, Any], export: tuple[str, str] | None) -> AssetRef:
        metadata: dict[str, Any] = {"file_id": str(item["id"])}
        if export:
            metadata["export_mime"] = export[0]
            digest = f"v{item.get('version', '')}:{item.get('modifiedTime', '')}"
        else:
            metadata["size_bytes"] = int(item.get("size") or 0)
            digest = f"{item.get('md5Checksum', '')}:{item.get('size', '')}"
        try:
            metadata["modified_ms"] = int(datetime.fromisoformat(
                str(item.get("modifiedTime", "")).replace("Z", "+00:00")).timestamp() * 1000)
        except ValueError:
            pass  # unknown: retention reports clock_unavailable, not 1970
        return AssetRef(locator=relative, filename=PurePosixPath(relative).name, digest=digest,
                        metadata=metadata)

    def refs_for(self, locators: list[str]) -> list[AssetRef]:  # no change watch here
        raise SourceError("watch_not_supported")

    # --- reading ----------------------------------------------------------------------
    def read(self, ref: AssetRef) -> bytes:
        if ref.metadata.get("size_bytes", 0) > MAX_BYTES:
            raise AssetReadError("file_size_limit")  # not downloaded
        file_id = str(ref.metadata.get("file_id", ""))
        if not FILE_ID.match(file_id):
            raise AssetReadError("read_failed")
        export = ref.metadata.get("export_mime")
        try:
            if export:
                data = self._get(f"/drive/v3/files/{file_id}/export", {"mimeType": str(export)})
            else:
                data = self._get(f"/drive/v3/files/{file_id}",
                                 {"alt": "media", "supportsAllDrives": "true"})
        except HttpStatus as exc:
            if exc.status in (0, 401):
                raise SourceError(_source_code(exc)) from None
            raise AssetReadError({403: "permission_denied", 404: "asset_vanished",
                                  429: "throttled", 503: "throttled"}.get(exc.status,
                                                                         "read_failed")) from None
        if len(data) > MAX_BYTES:
            raise AssetReadError("file_size_limit")  # an export has no size until made
        return data

    def stream(self, ref: AssetRef) -> Iterator[bytes]:
        """gap T116: a file past MAX_BYTES a block at a time, for the encrypted spool. Only a
        file with a size is streamed: a Google Docs export has none, so it is read whole."""
        file_id = str(ref.metadata.get("file_id", ""))
        if not FILE_ID.match(file_id):
            raise AssetReadError("read_failed")
        try:
            yield from self._get_stream(f"/drive/v3/files/{file_id}",
                                        {"alt": "media", "supportsAllDrives": "true"})
        except HttpStatus as exc:
            if exc.status in (0, 401):
                raise SourceError(_source_code(exc)) from None
            raise AssetReadError({403: "permission_denied", 404: "asset_vanished",
                                  429: "throttled", 503: "throttled"}.get(exc.status,
                                                                         "read_failed")) from None

    def probe(self, ref: AssetRef) -> None:
        self.read(ref)


def _unique(name: str, item_id: str, taken: set[str]) -> str:
    """The name, or, for a second item of the same name in a folder, name~<id start>.ext."""
    if name not in taken:
        taken.add(name)
        return name
    path = PurePosixPath(name)
    unique = f"{path.stem}~{item_id[:8]}{path.suffix}"
    taken.add(unique)
    return unique


def _source_code(exc: HttpStatus) -> str:
    return {0: "gdrive_unreachable", 401: "gdrive_auth_failed", 403: "gdrive_access_denied",
            404: "gdrive_folder_missing", 429: "gdrive_throttled"}.get(exc.status,
                                                                     "gdrive_list_failed")
