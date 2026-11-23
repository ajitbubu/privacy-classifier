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
"""

import urllib.parse
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

from ..extract.core import MAX_BYTES
from .base import AssetReadError, AssetRef, SourceError
from .http import HttpStatus as _Status
from .http import check_endpoint
from .sharepoint import SharePointConnector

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

    def _first_page(self, mailbox: str) -> str:
        query = {"$select": SELECT, "$top": str(PAGE)}
        if self.since_days:
            since = self._now() - timedelta(days=self.since_days)
            query["$filter"] = f"receivedDateTime ge {since.strftime('%Y-%m-%dT%H:%M:%SZ')}"
        return (f"{self.graph_url}/users/{urllib.parse.quote(mailbox, safe='')}/messages?"
                f"{urllib.parse.urlencode(query)}")

    def list_assets(self) -> Iterator[AssetRef]:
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
