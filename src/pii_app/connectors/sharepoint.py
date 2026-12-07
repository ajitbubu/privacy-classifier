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
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

from ..extract.core import MAX_BYTES
from .base import AssetReadError, AssetRef, Selection, SourceError, read_secret, replace_secret
from .http import LOCAL_HOSTS, Http, capped, check_endpoint
from .http import HttpStatus as _Status


def _check_endpoint(url: str) -> str:
    return check_endpoint(url, "sharepoint_endpoint_not_https")


@dataclass(frozen=True)
class Changes:
    """gap T117 S9c: one changes run's work from a change feed."""

    refs: list[AssetRef]  # files to read
    gone_items: set[str]  # item ids no longer in the scanned folder
    stale_folders: set[str]  # folder ids whose earlier files are gone
    state: dict[str, Any]  # the next checkpoint


def _ancestors(folders: dict[str, list[str]], folder_id: str, root: str) -> list[str]:
    """A folder's ancestors inside the scanned folder, nearest first."""
    found, at = [], folders.get(folder_id, [root])[0]
    while at != root and at in folders and at not in found:
        found.append(at)
        at = folders[at][0]
    return found


def _drop_subtree(folders: dict[str, list[str]], folder_id: str) -> None:
    gone = {folder_id}
    grew = True
    while grew:
        grew = False
        for child, (parent, _digest) in list(folders.items()):
            if parent in gone and child not in gone:
                gone.add(child)
                grew = True
    for child in gone:
        folders.pop(child, None)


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
        # gap T117 S9c: set by the runner for change feeds (keyring.mac and its key id)
        self.name_digest: Callable[[str], str] | None = None
        self.digest_key_id = ""
        self._folders: dict[str, list[str]] = {}  # folder id -> [parent id, keyed digest]
        self._root_id: str | None = None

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

    def _authorized(self, url: str, accept: str | None = None, prefer: str | None = None) -> bytes:
        """GET with the bearer token; on 401 (a token revoked or expired early),
        once more with a new token."""
        for attempt in range(2):
            headers = {"Authorization": f"Bearer {self._token_value()}"}
            if accept:
                headers["Accept"] = accept
            if prefer:
                headers["Prefer"] = prefer
            try:
                return self._send(urllib.request.Request(url, headers=headers))
            except _Status as exc:
                if exc.status != 401 or attempt:
                    raise
                self._token = None
        raise _Status(401)  # not reached: the second 401 is raised above

    def _get_json(self, url: str, prefer: str | None = None) -> dict[str, Any]:
        try:
            return cast(dict[str, Any], json.loads(self._authorized(url, "application/json",
                                                                    prefer)))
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
        self._folders = {}
        yield from self._walk(base, start, "", [], self._root_id or "")

    def _walk(self, base: str, start: str, start_prefix: str, start_chain: list[str],
              start_parent: str) -> Iterator[AssetRef]:
        """The files under one folder, its subfolders included. Each file's metadata names the
        folders above it inside the scanned folder (folder_ids), and with a change feed each
        folder is kept in the map as its parent and a keyed digest of its name (gap T117 S9c)."""
        pending = [(start, start_prefix, start_chain, start_parent)]
        while pending:
            next_url: str | None
            next_url, prefix, chain, parent = pending.pop()
            while next_url:
                url = next_url
                try:
                    page = self._get_json(url)
                except _Status as exc:
                    raise SourceError(self._source_code(exc, f"{self.code}_folder_missing")) from None
                for item in page.get("value", []):
                    relative = f"{prefix}{item['name']}"
                    if "folder" in item:
                        if self.name_digest is not None:
                            self._folders[item["id"]] = [parent, self.name_digest(
                                f"{parent}/{item['name']}")]
                        pending.append((f"{base}/items/{item['id']}/children", relative + "/",
                                        [*chain, item["id"]], item["id"]))
                        continue
                    ref = self._file_ref(item, relative, chain)
                    if ref is not None:
                        yield ref
                next_url = page.get("@odata.nextLink")
                self._same_host(next_url)

    def _same_host(self, url: str | None) -> None:
        if url and (urllib.parse.urlsplit(
                check_endpoint(url, f"{self.code}_endpoint_not_https")).netloc
                    != urllib.parse.urlsplit(self.graph_url).netloc):
            raise SourceError(f"{self.code}_list_failed")  # the token stays on Graph

    def _file_ref(self, item: dict[str, Any], relative: str, chain: list[str]) -> AssetRef | None:
        if "file" not in item or not self.selection.wanted(relative, self.stats):
            return None
        modified = item.get("lastModifiedDateTime", "")
        metadata: dict[str, Any] = {"size_bytes": item.get("size", 0), "item_id": item["id"]}
        if chain:
            metadata["folder_ids"] = chain
        try:
            metadata["modified_ms"] = int(datetime.fromisoformat(
                modified.replace("Z", "+00:00")).timestamp() * 1000)
        except ValueError:
            pass  # unknown: retention reports clock_unavailable, not 1970
        return AssetRef(
            locator=relative, filename=item["name"],
            digest=f"{item.get('eTag', '')}:{item.get('size', 0)}:"
                   f"{metadata.get('modified_ms', '')}",
            metadata=metadata)

    # --- changes (gap T117 S9c) -------------------------------------------------------
    def _scope(self) -> tuple[str, str]:
        """The drive's API base and the scanned folder's item id (the drive's root without one)."""
        base = f"{self.graph_url}/drives/{self._drive()}"
        url = f"{base}/root:/{urllib.parse.quote(self.folder)}" if self.folder else f"{base}/root"
        try:
            root = self._get_json(url)
        except _Status as exc:
            raise SourceError(self._source_code(exc, f"{self.code}_folder_missing")) from None
        return base, str(root["id"])

    def change_checkpoint(self) -> str:
        """Where changes start: Graph's delta link as of now (token=latest), taken by a full run
        before it lists, so a change made while it lists is read again by the next changes run,
        never missed. Graph keeps delta on a business drive's root only: the whole drive's
        changes, those outside the scanned folder left out."""
        base, self._root_id = self._scope()
        try:
            page = self._get_json(f"{base}/root/delta?token=latest")
        except _Status as exc:
            raise SourceError(self._source_code(exc, f"{self.code}_changes_failed")) from None
        link = page.get("@odata.deltaLink")
        if not isinstance(link, str):
            raise SourceError(f"{self.code}_changes_failed")
        self._same_host(link)
        return link

    def checkpoint_state(self, link: str) -> dict[str, Any]:
        """The change checkpoint a full run leaves: the delta link and the folder map its listing
        built (ids and keyed digests only; never names or paths)."""
        return {"delta": link, "root": self._root_id, "folders": self._folders,
                "key_id": self.digest_key_id}

    def changes(self, state: dict[str, Any]) -> "Changes":
        """What changed since the checkpoint: files to read (new, changed, renamed or moved in;
        the files of a renamed or moved folder, listed again), item ids gone (deleted, moved out
        of the scanned folder, or no longer selected) and folders whose earlier files are gone,
        with the next checkpoint. An expired delta link (410) or a checkpoint under another key
        is {code}_changes_expired: changes wait for the next full run."""
        if self.name_digest is None or state.get("key_id") != self.digest_key_id:
            raise SourceError(f"{self.code}_changes_expired")
        folders: dict[str, list[str]] = {k: list(v) for k, v in state["folders"].items()}
        root, url = str(state["root"]), state.get("delta")
        self._same_host(url)
        items: list[dict[str, Any]] = []
        link = None
        while url:
            try:
                page = self._get_json(url)
            except _Status as exc:
                if exc.status == 410:  # resyncRequired: the link is too old
                    raise SourceError(f"{self.code}_changes_expired") from None
                raise SourceError(self._source_code(exc, f"{self.code}_changes_failed")) from None
            items.extend(page.get("value", []))
            url, link = page.get("@odata.nextLink"), page.get("@odata.deltaLink")
            self._same_host(url)
        if not isinstance(link, str):
            raise SourceError(f"{self.code}_changes_failed")
        self._same_host(link)
        # An item listed more than once (changed again between pages) is as its last entry says:
        # two entries of one folder under different parents would never settle below.
        items = list({str(item.get("id", "")): item for item in items}.values())

        gone_items: set[str] = set()
        stale: set[str] = set()  # folders whose earlier files are gone (deleted, moved, renamed)
        relist: list[str] = []
        for item in items:
            if "deleted" in item:
                if item["id"] == root:
                    stale.add(root)
                elif item["id"] in folders:
                    stale.add(item["id"])
                else:
                    gone_items.add(item["id"])
        for folder_id in stale:
            _drop_subtree(folders, folder_id)
        settled = False
        while not settled:  # parents may come after their children: until nothing moves
            settled = True
            for item in items:
                if "folder" not in item or "deleted" in item or item["id"] == root:
                    continue
                parent = str((item.get("parentReference") or {}).get("id", ""))
                inside = parent == root or parent in folders
                known = folders.get(item["id"])
                if inside:
                    entry = [parent, self.name_digest(f"{parent}/{item['name']}")]
                    if known != entry:
                        if known is not None:
                            stale.add(item["id"])  # renamed or moved: its files' paths changed
                        folders[item["id"]] = entry
                        relist.append(item["id"])
                        settled = False
                elif known is not None:  # moved out of the scanned folder
                    stale.add(item["id"])
                    _drop_subtree(folders, item["id"])
                    settled = False
        relist = [f for f in dict.fromkeys(relist) if f in folders
                  and not any(a in relist for a in _ancestors(folders, f, root))]
        base = f"{self.graph_url}/drives/{self._drive()}"
        refs: dict[str, AssetRef] = {}
        self._folders = folders
        for folder_id in relist:
            prefix, chain = self._place(base, folder_id, folders, root)
            if prefix is None:
                continue
            for ref in self._walk(base, f"{base}/items/{folder_id}/children", prefix,
                                  chain, folder_id):
                refs[ref.metadata["item_id"]] = ref
        for item in items:
            if "file" not in item or "deleted" in item or item["id"] in refs:
                continue
            parent = str((item.get("parentReference") or {}).get("id", ""))
            if parent != root and parent not in folders:
                gone_items.add(item["id"])  # outside the scanned folder (moved out, or never in)
                continue
            prefix, chain = self._place(base, parent, folders, root)
            found = None if prefix is None else self._file_ref(item, prefix + item["name"], chain)
            if found is None:
                gone_items.add(item["id"])  # no longer selected
            else:
                refs[item["id"]] = found
        state = {"delta": link, "root": root, "folders": folders, "key_id": self.digest_key_id}
        return Changes(list(refs.values()), gone_items, stale, state)

    def _place(self, base: str, folder_id: str, folders: dict[str, list[str]],
               root: str) -> tuple[str | None, list[str]]:
        """A folder's path inside the scanned folder ("" for it, else "a/b/") and the folder ids
        from the top down, asked of Graph (the checkpoint keeps no names). None: outside."""
        chain = [*reversed(_ancestors(folders, folder_id, root)), folder_id] \
            if folder_id != root else []
        if folder_id == root:
            return "", chain
        try:
            item = self._get_json(f"{base}/items/{folder_id}")
        except _Status as exc:
            if exc.status == 404:
                return None, chain
            raise SourceError(self._source_code(exc, f"{self.code}_changes_failed")) from None
        parent_path = str((item.get("parentReference") or {}).get("path", ""))
        scope = "/root:" + (f"/{self.folder}" if self.folder else "")
        at = parent_path.find(scope)
        if at < 0:
            return None, chain
        rest = parent_path[at + len(scope):]
        if rest and not rest.startswith("/"):
            return None, chain  # another folder whose name starts the same
        inner = rest.strip("/")
        inner = urllib.parse.unquote(inner)
        return (f"{inner}/" if inner else "") + f"{item['name']}/", chain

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
