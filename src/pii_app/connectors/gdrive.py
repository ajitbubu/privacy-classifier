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
- Changes between full runs (gap T117 S9c3; the job's changes: delta): a full run takes Drive's
  start page token before it lists and keeps it with the folder map its listing built (folder
  ids, each with its parent and a keyed digest of its name as listed: never names or paths). A
  changes run reads changes.list from the token: a file removed, trashed or moved out is gone, a
  folder removed, trashed, renamed or moved has its earlier files gone and, when still inside,
  is listed again; a new or changed file is read under its path, built from its folders' names
  asked of Drive (each folder whose files changed listed once, so a second file of the same
  name gets the same "~" name as in a full listing, and same-name files beside it are read
  again). A token Drive refuses (400 or 410) is gdrive_changes_expired: changes wait for the
  next full run. Sharing changes are not tracked.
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
from .sharepoint import Changes, _ancestors, _drop_subtree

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
CHANGE_FIELDS = ("nextPageToken, newStartPageToken, changes(changeType, fileId, removed, "
                 "file(id, name, mimeType, parents, trashed))")  # gap T117 S9c3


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
        # gap T117 S9c3: set by a job with changes: delta (jobs.run_job)
        self.name_digest: Callable[[str], str] | None = None
        self.digest_key_id = ""
        self._root = self.folder_id  # the scanned folder's real id, once asked
        self._folders: dict[str, list[str]] = {}  # folder id -> [parent id, name digest]
        self._names_of: dict[str, dict[str, tuple[dict[str, Any], str, tuple[str, str] | None]]] = {}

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

    def _named(self, folder: str) -> dict[str, tuple[dict[str, Any], str, tuple[str, str] | None]]:
        """A folder's items by id, each with its name as a full listing gives it ("/" made "_",
        an export's extension added, "~" for a second of one name) and its export, if any.
        Shortcuts, unsupported Google types and ids that are not ids are counted and left out."""
        named: dict[str, tuple[dict[str, Any], str, tuple[str, str] | None]] = {}
        taken: set[str] = set()
        for item in self._children(folder):
            item_id, mime = str(item.get("id", "")), str(item.get("mimeType", ""))
            if not FILE_ID.match(item_id):
                self.stats["skipped_unsupported"] += 1  # never put into a query or a path
                continue
            name = str(item.get("name", "")).replace("/", "_") or item_id
            if mime == FOLDER:
                named[item_id] = (item, _unique(name, item_id, taken), None)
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
            named[item_id] = (item, _unique(name, item_id, taken), export)
        return named

    def list_assets(self) -> Iterator[AssetRef]:
        if not FILE_ID.match(self.folder_id):
            raise SourceError("gdrive_folder_missing")
        self._folders = {}
        yield from self._walk(self._root, "", [], {self._root})

    def _walk(self, start: str, start_prefix: str, start_chain: list[str],
              seen_folders: set[str]) -> Iterator[AssetRef]:
        """The files under one folder, its subfolders included. With a change feed each file's
        metadata names the folders above it inside the scanned folder (folder_ids) and each
        folder is kept in the map as its parent and a keyed digest of its name (gap T117 S9c3)."""
        pending = [(start, start_prefix, start_chain)]
        while pending:
            folder, prefix, chain = pending.pop()
            for item_id, (item, name, export) in self._named(folder).items():
                if str(item.get("mimeType", "")) == FOLDER:
                    if item_id not in seen_folders:  # a folder can have several parents
                        seen_folders.add(item_id)
                        if self.name_digest is not None:
                            self._folders[item_id] = [folder, self.name_digest(f"{folder}/{name}")]
                        pending.append((item_id, f"{prefix}{name}/", [*chain, item_id]))
                    continue
                relative = f"{prefix}{name}"
                if not self.selection.wanted(relative, self.stats):
                    continue
                yield self._ref(relative, item, export, chain if self.name_digest else [])

    @staticmethod
    def _ref(relative: str, item: dict[str, Any], export: tuple[str, str] | None,
             chain: list[str] | None = None) -> AssetRef:
        metadata: dict[str, Any] = {"file_id": str(item["id"])}
        if chain:
            metadata["folder_ids"] = chain  # gap T117 S9c3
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

    # --- changes (gap T117 S9c3) ------------------------------------------------------
    def change_checkpoint(self) -> str:
        """Where changes start: Drive's start page token as of now, taken by a full run before
        it lists, so a change made while it lists is read again, never missed. Also asks the
        scanned folder's real id (parents name it, never "root")."""
        if not FILE_ID.match(self.folder_id):
            raise SourceError("gdrive_folder_missing")
        params = {"supportsAllDrives": "true"}
        try:
            found = json.loads(self._get(f"/drive/v3/files/{self.folder_id}",
                                         {"fields": "id", **params}))
            self._root = str(found["id"])
            if self.drive_id:
                params["driveId"] = self.drive_id
            token = json.loads(self._get("/drive/v3/changes/startPageToken", params))
        except HttpStatus as exc:
            raise SourceError(_source_code(exc)) from None
        except (ValueError, KeyError, TypeError):
            raise SourceError("gdrive_changes_failed") from None
        if not FILE_ID.match(self._root) or not isinstance(token.get("startPageToken"), str):
            raise SourceError("gdrive_changes_failed")
        return str(token["startPageToken"])

    def checkpoint_state(self, token: str) -> dict[str, Any]:
        """The change checkpoint a full run leaves: the page token and the folder map its listing
        built (ids and keyed digests only; never names or paths)."""
        return {"token": token, "root": self._root, "folders": self._folders,
                "key_id": self.digest_key_id}

    def _feed(self, token: str) -> tuple[list[dict[str, Any]], str]:
        """Every change since token, and the token to start from next time."""
        params = {"pageToken": token, "fields": CHANGE_FIELDS, "pageSize": "1000",
                  "includeRemoved": "true", "supportsAllDrives": "true",
                  "includeItemsFromAllDrives": "true"}
        if self.drive_id:
            params["driveId"] = self.drive_id
        found: list[dict[str, Any]] = []
        while True:
            try:
                page = cast(dict[str, Any], json.loads(self._get("/drive/v3/changes", params)))
            except HttpStatus as exc:
                if exc.status in (400, 410):  # a token Drive no longer takes
                    raise SourceError("gdrive_changes_expired") from None
                raise SourceError(_source_code(exc)) from None
            except ValueError:
                raise SourceError("gdrive_changes_failed") from None
            found.extend(change for change in page.get("changes") or []
                         if change.get("changeType", "file") == "file")
            if isinstance(page.get("newStartPageToken"), str):
                return found, str(page["newStartPageToken"])
            following = page.get("nextPageToken")
            if not isinstance(following, str):
                raise SourceError("gdrive_changes_failed")
            params = {**params, "pageToken": following}

    def _names(self, folder: str) -> dict[str, tuple[dict[str, Any], str, tuple[str, str] | None]]:
        if folder not in self._names_of:
            self._names_of[folder] = self._named(folder)
        return self._names_of[folder]

    def _prefix(self, folder: str, root: str) -> str | None:
        """A folder's path inside the scanned folder ("" for it, else "a/b/"), from its folders'
        names asked of Drive; None when a folder on the way is no longer there."""
        parts: list[str] = []
        at, seen = folder, set()
        while at != root:
            if at in seen or at not in self._folders:
                return None
            seen.add(at)
            parent = self._folders[at][0]
            entry = self._names(parent).get(at)
            if entry is None:
                return None
            parts.append(entry[1])
            at = parent
        return "".join(f"{part}/" for part in reversed(parts))

    def changes(self, state: dict[str, Any]) -> Changes:
        """What changed since the checkpoint (see the module docstring), with the next one. A
        checkpoint under another key is gdrive_changes_expired, as is a token Drive refuses."""
        if self.name_digest is None or state.get("key_id") != self.digest_key_id:
            raise SourceError("gdrive_changes_expired")
        digest = self.name_digest
        root = str(state["root"])
        folders: dict[str, list[str]] = {k: list(v) for k, v in state["folders"].items()}
        self._folders, self._names_of, self._root = folders, {}, root
        found, token = self._feed(str(state["token"]))
        # A file changed more than once is as its last change says (see sharepoint.changes).
        found = list({str(change.get("fileId", "")): change for change in found}.values())

        def parent_of(change: dict[str, Any]) -> str:
            parents = (change.get("file") or {}).get("parents") or []
            return str(parents[0]) if parents else ""

        def is_folder(change: dict[str, Any]) -> bool:
            return (change.get("file") or {}).get("mimeType") == FOLDER

        gone_items: set[str] = set()
        stale: set[str] = set()  # folders whose earlier files are gone
        relist: list[str] = []
        live = []
        for change in found:
            file_id = str(change.get("fileId", ""))
            if change.get("removed") or (change.get("file") or {}).get("trashed"):
                if file_id == root or file_id in folders:
                    stale.add(file_id)
                    _drop_subtree(folders, file_id)
                else:
                    gone_items.add(file_id)
            elif FILE_ID.match(file_id):
                live.append(change)
        if root in stale:
            return Changes([], gone_items, stale, {"token": token, "root": root,
                                                   "folders": {}, "key_id": self.digest_key_id})
        settled = False
        while not settled:  # parents may come after their children: until nothing moves
            settled = True
            for change in live:
                file_id = str(change["fileId"])
                if not is_folder(change) or file_id == root:
                    continue
                parent = parent_of(change)
                known = folders.get(file_id)
                if parent == root or parent in folders:
                    here = self._names(parent).get(file_id)
                    entry = None if here is None else [parent, digest(f"{parent}/{here[1]}")]
                    if entry is not None and known != entry:
                        if known is not None:
                            stale.add(file_id)  # renamed or moved: its files' paths changed
                        folders[file_id] = entry
                        relist.append(file_id)
                        settled = False
                elif known is not None:  # moved out of the scanned folder
                    stale.add(file_id)
                    _drop_subtree(folders, file_id)
                    settled = False
            for parent in list(self._names_of):  # a folder renamed by a same-name neighbour
                for child, (item, name, _export) in self._names(parent).items():
                    entry = [parent, digest(f"{parent}/{name}")]
                    if (str(item.get("mimeType", "")) == FOLDER and child in folders
                            and folders[child] != entry):
                        stale.add(child)
                        folders[child] = entry
                        relist.append(child)
                        settled = False
        relist = [f for f in dict.fromkeys(relist) if f in folders
                  and not any(a in relist for a in _ancestors(folders, f, root))]
        refs: dict[str, AssetRef] = {}
        for folder in relist:
            prefix = self._prefix(folder, root)
            if prefix is None:
                continue
            chain = [*reversed(_ancestors(folders, folder, root)), folder]
            for ref in self._walk(folder, prefix, chain, {folder}):
                refs[ref.metadata["file_id"]] = ref
        for change in live:
            file_id = str(change["fileId"])
            if is_folder(change) or file_id in refs:
                continue
            parent = parent_of(change)
            if parent != root and parent not in folders:
                gone_items.add(file_id)  # outside the scanned folder (moved out, or never in)
                continue
            prefix = self._prefix(parent, root)
            siblings = self._names(parent)
            if prefix is None or file_id not in siblings:
                gone_items.add(file_id)  # gone meanwhile, or no longer a type that is read
                continue
            raw = str(siblings[file_id][0].get("name", ""))
            chain = [*reversed(_ancestors(folders, parent, root)), parent] if parent != root else []
            for other, (item, name, export) in siblings.items():  # itself, and same-name files
                if other in refs or str(item.get("mimeType", "")) == FOLDER:
                    continue
                if other != file_id and str(item.get("name", "")) != raw:
                    continue
                if self.selection.wanted(prefix + name, self.stats):
                    refs[other] = self._ref(prefix + name, item, export, chain)
                elif other == file_id:
                    gone_items.add(file_id)  # no longer selected
        return Changes(list(refs.values()), gone_items, stale,
                       {"token": token, "root": root, "folders": folders,
                        "key_id": self.digest_key_id})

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
