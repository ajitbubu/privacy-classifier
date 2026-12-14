"""Microsoft 365 Mail through Microsoft Graph (gap T63).

The messages of the mailboxes a source lists, and only those (user decision 2026-11-23): each
message is one asset, read whole as MIME (Graph's /messages/{id}/$value) and scanned as an
.eml is: headers, text and HTML bodies, and attachments of the supported types, one level
(extract/core.py).

- The app signs in as SharePoint Online's does (connectors/sharepoint.py: client credentials,
  throttling, the token only to Graph). It needs the Graph application permission Mail.Read,
  with admin consent, which reaches every mailbox in the tenant: an Exchange Online application
  access policy should narrow the app to the listed mailboxes (docs/runbooks/m365-mail.md).
- A message is skipped when unchanged (its change key); `since_days` reads only messages
  received in the last N days. Messages in every folder are listed, Deleted Items included.
- A message over the extraction limit is refused (file_size_limit), never cut short.
- Error codes are m365mail_*: m365mail_mailbox_missing when a listed mailbox does not exist or
  the app may not open it. Locators (mailbox/message id) are masked before they are stored.
- Needs outbound access to login.microsoftonline.com and graph.microsoft.com (gap F2).
- gap T117 S9c: with changes: delta, the full run lists each mailbox through Graph's delta feeds
  (its folders', then each folder's messages') and keeps each feed's link as the checkpoint; a
  changes run reads the messages new or changed since, and marks gone those the feed reports
  removed (deleted, or moved: a moved message has a new id in its new folder, read there) and
  those of a folder deleted. Mailboxes are kept in the checkpoint by keyed digest and taken out
  of its links, never stored. A mailbox added to the job since is listed by the next full run.
"""

import re
import urllib.parse
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

from ..extract.core import MAX_BYTES
from .base import AssetReadError, AssetRef, SourceError
from .http import HttpStatus as _Status
from .http import check_endpoint
from .sharepoint import Changes, SharePointConnector

PAGE = 100
SELECT = "id,changeKey,lastModifiedDateTime,receivedDateTime"


class M365MailConnector(SharePointConnector):
    kind = "m365mail"
    code = "m365mail"

    def __init__(self, *, tenant_id: str, client_id: str, client_secret_secret: str,
                 mailboxes: list[str], since_days: int | None = None,
                 refresh_token_secret: str | None = None,
                 graph_url: str = "https://graph.microsoft.com/v1.0",
                 authority: str = "https://login.microsoftonline.com",
                 sleep: Callable[[float], None] | None = None,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC)):
        super().__init__(tenant_id=tenant_id, client_id=client_id,
                         client_secret_secret=client_secret_secret, site_hostname="",
                         site_path="", drive="", refresh_token_secret=refresh_token_secret,
                         graph_url=graph_url, authority=authority, sleep=sleep)
        self.mailboxes = list(dict.fromkeys(mailboxes))  # each once, in order
        self.since_days = since_days
        self._now = now
        self.stats.update({"mailboxes": 0, "messages": 0})
        self._boxes: dict[str, dict[str, Any]] = {}  # gap T117 S9c: the checkpoint being built

    def _first_page(self, mailbox: str) -> str:
        query = {"$select": SELECT, "$top": str(PAGE)}
        if self.since_days:
            since = self._now() - timedelta(days=self.since_days)
            query["$filter"] = f"receivedDateTime ge {since.strftime('%Y-%m-%dT%H:%M:%SZ')}"
        return (f"{self.graph_url}/users/{urllib.parse.quote(mailbox, safe='')}/messages?"
                f"{urllib.parse.urlencode(query)}")

    def list_assets(self) -> Iterator[AssetRef]:
        if self.name_digest is not None:  # gap T117 S9c: the job reads changes
            yield from self._list_by_feed()
            return
        graph = urllib.parse.urlsplit(self.graph_url).netloc
        for mailbox in self.mailboxes:
            self.stats["mailboxes"] += 1
            next_url: str | None = self._first_page(mailbox)
            while next_url:
                try:
                    page = self._get_json(next_url)
                except _Status as exc:
                    raise SourceError(self._source_code(exc, "m365mail_mailbox_missing")) from None
                for item in page.get("value", []):
                    if not isinstance(item, dict) or not item.get("id"):
                        continue
                    self.stats["messages"] += 1
                    # never the address: metadata is stored as is, the locator masked (review)
                    metadata: dict[str, Any] = {"message_id": str(item["id"])}
                    received = str(item.get("receivedDateTime") or "")
                    try:
                        metadata["modified_ms"] = int(datetime.fromisoformat(
                            received.replace("Z", "+00:00")).timestamp() * 1000)
                    except ValueError:
                        pass  # unknown: retention reports clock_unavailable, not 1970
                    yield AssetRef(
                        locator=f"{mailbox}/{item['id']}", filename="message.eml",
                        digest=f"{item.get('changeKey', '')}:{item.get('lastModifiedDateTime', '')}",
                        metadata=metadata)
                next_url = page.get("@odata.nextLink")
                if next_url and urllib.parse.urlsplit(check_endpoint(
                        next_url, f"{self.code}_endpoint_not_https")).netloc != graph:
                    raise SourceError(f"{self.code}_list_failed")  # the token stays on Graph

    # --- changes (gap T117 S9c) -------------------------------------------------------
    def _box(self, mailbox: str) -> str:
        return f"{self.graph_url}/users/{urllib.parse.quote(mailbox, safe='')}"

    def _key(self, mailbox: str) -> str:
        assert self.name_digest is not None
        return self.name_digest(f"mailbox\0{mailbox.lower()}")

    def _strip(self, link: str, mailbox: str) -> str:
        """A feed's link as kept: the mailbox's address taken out (put back by _restore), in any
        case and as a path segment or a key (/users('...')/); a link that still names it is
        never kept (gap T117 S9c2: no address in the checkpoint)."""
        forms = {urllib.parse.quote(mailbox, safe=""), urllib.parse.quote(mailbox), mailbox}
        for form in sorted(forms, key=len, reverse=True):
            link = re.sub(rf"/users/{re.escape(form)}/", "/users/{mailbox}/", link, flags=re.I)
            link = re.sub(rf"/users\('{re.escape(form)}'\)/", "/users('{mailbox}')/", link,
                          flags=re.I)
        if mailbox.lower() in urllib.parse.unquote(link).lower():
            raise SourceError(f"{self.code}_changes_failed")
        return link

    def _restore(self, link: str, mailbox: str) -> str:
        quoted = urllib.parse.quote(mailbox, safe="")
        url = link.replace("/users/{mailbox}/", f"/users/{quoted}/").replace(
            "/users('{mailbox}')/", f"/users('{quoted}')/")
        self._same_host(url)
        return url

    def change_checkpoint(self) -> str:
        """Mail's feeds start with the listing itself (each feed's first round lists everything,
        and its link reads what changed since): nothing to take before."""
        self._boxes = {}
        return ""

    def checkpoint_state(self, link: str) -> dict[str, Any]:
        return {"boxes": self._boxes, "key_id": self.digest_key_id}

    def _feed(self, url: str, mailbox: str) -> Iterator[tuple[str, Any]]:
        """A delta feed's items ("item", item), page by page, then ("link", its delta link)."""
        next_url: str | None = url
        while next_url:
            try:
                page = self._get_json(next_url, prefer=f"odata.maxpagesize={PAGE}")
            except _Status as exc:
                if exc.status == 410:  # the link is too old
                    raise SourceError(f"{self.code}_changes_expired") from None
                lowered = next_url.lower()
                if exc.status == 404 and "/mailfolders/" in lowered and "/messages/" in lowered:
                    yield ("folder_gone", None)
                    return
                raise SourceError(self._source_code(exc, "m365mail_mailbox_missing")) from None
            for item in page.get("value", []):
                if isinstance(item, dict) and item.get("id"):
                    yield ("item", item)
            next_url = page.get("@odata.nextLink")
            self._same_host(next_url)
            link = page.get("@odata.deltaLink")
            if next_url is None:
                if not isinstance(link, str):
                    raise SourceError(f"{self.code}_changes_failed")
                self._same_host(link)
                yield ("link", self._strip(link, mailbox))

    def _first_messages(self, mailbox: str, folder_id: str) -> str:
        query = {"$select": SELECT}
        if self.since_days:
            since = self._now() - timedelta(days=self.since_days)
            query["$filter"] = f"receivedDateTime ge {since.strftime('%Y-%m-%dT%H:%M:%SZ')}"
        return (f"{self._box(mailbox)}/mailFolders/{urllib.parse.quote(folder_id, safe='')}"
                f"/messages/delta?{urllib.parse.urlencode(query)}")

    def _message_ref(self, mailbox: str, folder_id: str, item: dict[str, Any]) -> AssetRef:
        self.stats["messages"] += 1
        # never the address: metadata is stored as is, the locator masked (review)
        metadata: dict[str, Any] = {"message_id": str(item["id"]), "folder_ids": [folder_id]}
        received = str(item.get("receivedDateTime") or "")
        try:
            metadata["modified_ms"] = int(datetime.fromisoformat(
                received.replace("Z", "+00:00")).timestamp() * 1000)
        except ValueError:
            pass  # unknown: retention reports clock_unavailable, not 1970
        return AssetRef(
            locator=f"{mailbox}/{item['id']}", filename="message.eml",
            digest=f"{item.get('changeKey', '')}:{item.get('lastModifiedDateTime', '')}",
            metadata=metadata)

    def _read_folder(self, mailbox: str, folder_id: str, url: str,
                     gone: set[str]) -> Iterator[AssetRef | str | None]:
        """One folder's message feed: its messages as refs, removed ones into gone, and last its
        link (None when the folder is gone)."""
        for kind, value in self._feed(url, mailbox):
            if kind == "item":
                if "@removed" in value:
                    gone.add(str(value["id"]))
                else:
                    yield self._message_ref(mailbox, folder_id, value)
            elif kind == "link":
                yield str(value)
            else:
                yield None

    def _folder_feed(self, mailbox: str, url: str) -> tuple[list[str], list[str], str]:
        """A mailbox's folder feed: folder ids added or changed, those removed, and its link."""
        present: list[str] = []
        removed: list[str] = []
        link = ""
        for kind, value in self._feed(url, mailbox):
            if kind == "item":
                (removed if "@removed" in value else present).append(str(value["id"]))
            elif kind == "link":
                link = str(value)
        return present, removed, link

    def _list_by_feed(self) -> Iterator[AssetRef]:
        gone: set[str] = set()
        for mailbox in self.mailboxes:
            self.stats["mailboxes"] += 1
            present, _removed, folders_link = self._folder_feed(
                mailbox, f"{self._box(mailbox)}/mailFolders/delta?$select=id")
            messages: dict[str, str] = {}
            for folder_id in present:
                for found in self._read_folder(mailbox, folder_id,
                                               self._first_messages(mailbox, folder_id), gone):
                    if isinstance(found, AssetRef):
                        yield found
                    elif isinstance(found, str):
                        messages[folder_id] = found
            self._boxes[self._key(mailbox)] = {"folders": folders_link, "messages": messages}

    def changes(self, state: dict[str, Any]) -> Changes:
        """What changed in each mailbox since the checkpoint (see the module docstring). An
        expired link (410) or a checkpoint under another key is m365mail_changes_expired."""
        if self.name_digest is None or state.get("key_id") != self.digest_key_id:
            raise SourceError(f"{self.code}_changes_expired")
        boxes: dict[str, Any] = state.get("boxes") or {}
        refs: list[AssetRef] = []
        gone: set[str] = set()
        stale: set[str] = set()
        kept: dict[str, Any] = {}
        for mailbox in self.mailboxes:
            key = self._key(mailbox)
            entry = boxes.get(key)
            if entry is None:
                continue  # added to the job since the full run: its next full run lists it
            present, removed, folders_link = self._folder_feed(
                mailbox, self._restore(entry["folders"], mailbox))
            messages: dict[str, str] = dict(entry.get("messages") or {})
            for folder_id in removed:
                messages.pop(folder_id, None)
                stale.add(folder_id)
            starts = {folder_id: self._first_messages(mailbox, folder_id)
                      for folder_id in present if folder_id not in messages}
            starts.update({folder_id: self._restore(link, mailbox)
                           for folder_id, link in messages.items()})
            for folder_id, url in starts.items():
                link: str | None = None
                for found in self._read_folder(mailbox, folder_id, url, gone):
                    if isinstance(found, AssetRef):
                        refs.append(found)
                    else:
                        link = found
                if link is None:  # the folder is gone
                    messages.pop(folder_id, None)
                    stale.add(folder_id)
                else:
                    messages[folder_id] = link
            kept[key] = {"folders": folders_link, "messages": messages}
        return Changes(refs, gone, stale, {"boxes": kept, "key_id": self.digest_key_id})

    def refs_for(self, locators: list[str]) -> list[AssetRef]:
        raise SourceError("watch_not_supported")

    def read(self, ref: AssetRef) -> bytes:
        message_id = str(ref.metadata["message_id"])
        if not ref.locator.endswith("/" + message_id):
            raise AssetReadError("read_failed")
        mailbox = urllib.parse.quote(ref.locator[:-len(message_id) - 1], safe="")
        message = urllib.parse.quote(message_id, safe="")
        try:
            data = self._authorized(f"{self.graph_url}/users/{mailbox}/messages/{message}/$value")
        except _Status as exc:
            raise AssetReadError({403: "permission_denied", 404: "asset_vanished",
                                  429: "throttled"}.get(exc.status, "read_failed")) from None
        if len(data) > MAX_BYTES:
            raise AssetReadError("file_size_limit")  # never cut short
        return data

    def probe(self, ref: AssetRef) -> None:
        self.read(ref)
