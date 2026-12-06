"""Slack channel messages and files through the Web API (gap T99). Standard library only.

The customer's own internal Slack app (not one distributed to other workspaces: Slack cuts
those to one history call a minute) with a bot token from a secret, read scopes only
(channels:read, channels:history, groups:read, groups:history, files:read). The scanner never
joins a channel: an admin adds the app to each channel to scan. Direct messages and group DMs
are never read (they need Slack's Discovery API, Enterprise Grid only).

- Listing: the public and private channels the app is a member of (conversations.list),
  matched by name with include/exclude; public channels it is not in are counted
  (channels_not_member), so coverage is never overstated. Names are used for matching only:
  locators carry the channel's id, never its name.
- One document per channel per calendar month (UTC), for the last `months` months:
  channels/<id>/<yyyy-mm>.jsonl, one JSON line per message ({"text": ...}) oldest first, each
  thread's replies after their parent (a thread belongs to its parent's month), after a first
  line with the month's message count (a quiet month is not an empty file). Only message text
  is read: no author, no timestamp. A closed month's change token never changes, so it is read
  once and skipped after (until a full rescan); the current month is read every run.
- Files shared in those channels since the window began (files.list), one asset each at
  channels/<id>/files/<file id>/<name>, read as any file and skipped when unchanged; a file
  shared in two channels is listed once; types the extractors cannot read are counted, not
  listed. The download goes to files_url's host only, with the
  token; a file over the extraction limit is not downloaded.
- Calls go to api_url only (https); redirects are never followed; 429 waited out
  (connectors/http.py).
- Errors carry fixed codes, never the token, names, ids of messages or values.
"""

import calendar
import fnmatch
import json
import re
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any, cast

from ..extract.core import MAX_BYTES
from .base import AssetReadError, AssetRef, Selection, SourceError, read_secret
from .http import Http, HttpStatus, capped, check_endpoint

API_URL = "https://slack.com/api"
FILES_URL = "https://files.slack.com"
CHANNEL_ID = re.compile(r"^[CG][A-Z0-9]{2,30}$")
FILE_ID = re.compile(r"^F[A-Z0-9]{2,30}$")
MONTH = re.compile(r"^\d{4}-\d{2}$")
AUTH_ERRORS = {"invalid_auth", "not_authed", "account_inactive", "token_revoked",
               "token_expired", "not_allowed_token_type"}
PAGE = 200


class SlackError(Exception):
    """Slack answered ok: false with this error name (a fixed word from Slack, no values)."""

    def __init__(self, name: str):
        self.name = name
        super().__init__(name)


class SlackConnector:
    kind = "slack"

    def __init__(self, *, bot_token_secret: str, include: list[str] | None = None,
                 exclude: list[str] | None = None, months: int = 12, files: bool = True,
                 api_url: str = API_URL, files_url: str = FILES_URL,
                 clock: Callable[[], float] | None = None,
                 sleep: Callable[[float], None] | None = None):
        self.api_url = check_endpoint(api_url, "slack_endpoint_not_https")
        self.files_url = check_endpoint(files_url, "slack_endpoint_not_https")
        self.bot_token_secret = bot_token_secret
        self.include = include if include is not None else ["*"]
        self.exclude = exclude or []
        self.months, self.files = months, files
        self.clock = clock or (lambda: time.time())
        self.stats = {"channels": 0, "channels_not_member": 0, "messages": 0, "files": 0,
                      "throttled_retries": 0}
        self._http = Http(self.stats, sleep)
        self._token: str | None = None
        self._types = Selection(None, None)  # files the extractors read; the rest counted

    # --- HTTP -------------------------------------------------------------------------
    def _bearer(self) -> str:
        if self._token is None:
            self._token = read_secret(self.bot_token_secret, "slack_secret_unreadable")
        return self._token

    def _call(self, method: str, **params: str) -> dict[str, Any]:
        """A Web API method (GET) as JSON; SlackError when Slack answers ok: false."""
        request = urllib.request.Request(
            f"{self.api_url}/{method}?{urllib.parse.urlencode(params)}",
            headers={"Authorization": f"Bearer {self._bearer()}", "Accept": "application/json"})
        try:
            data = cast(dict[str, Any], json.loads(self._http.send(request)))
        except ValueError:
            raise HttpStatus(1) from None
        if not data.get("ok"):
            raise SlackError(str(data.get("error") or "unknown"))
        return data

    def _cursor_pages(self, method: str, key: str, **params: str) -> Iterator[dict[str, Any]]:
        """The items under key of every page of a cursor-paged method."""
        cursor = ""
        while True:
            page = self._call(method, **params, limit=str(PAGE), **({"cursor": cursor} if cursor else {}))
            yield from page.get(key) or []
            cursor = str((page.get("response_metadata") or {}).get("next_cursor") or "")
            if not cursor:
                return

    # --- listing ----------------------------------------------------------------------
    def _selected(self, name: str) -> bool:
        def matches(patterns: list[str]) -> bool:  # channel names ignore case
            return any(fnmatch.fnmatch(name.lower(), p.lower()) for p in patterns)

        return matches(self.include) and not matches(self.exclude)

    def _window(self) -> list[tuple[str, int, int]]:
        """(yyyy-mm, start, end) of each month in the window, oldest first, the current last."""
        now = datetime.fromtimestamp(self.clock(), UTC)
        year, month = now.year, now.month
        out = []
        for _ in range(self.months):
            start = calendar.timegm((year, month, 1, 0, 0, 0))
            end = calendar.timegm((year + (month == 12), month % 12 + 1, 1, 0, 0, 0))
            out.append((f"{year:04d}-{month:02d}", start, end))
            year, month = (year - 1, 12) if month == 1 else (year, month - 1)
        return out[::-1]

    def list_assets(self) -> Iterator[AssetRef]:
        try:
            self._call("auth.test")  # the token works, before anything is listed
            channels = list(self._cursor_pages(
                "conversations.list", "channels", types="public_channel,private_channel",
                exclude_archived="true"))
        except (HttpStatus, SlackError) as exc:
            raise SourceError(_source_code(exc)) from None
        window = self._window()
        now = int(self.clock())
        seen_files: set[str] = set()
        for channel in sorted(channels, key=lambda c: str(c.get("id", ""))):
            channel_id = str(channel.get("id", ""))
            if not CHANNEL_ID.match(channel_id):
                continue
            if not channel.get("is_member"):
                self.stats["channels_not_member"] += 1  # not added: not covered, and counted
                continue
            if not self._selected(str(channel.get("name") or "")):
                continue
            self.stats["channels"] += 1
            created = int(channel.get("created") or 0)
            for label, start, end in window:
                if end <= created:
                    continue  # before the channel existed
                closed = end <= now
                yield AssetRef(
                    locator=f"channels/{channel_id}/{label}.jsonl", filename=f"{label}.jsonl",
                    digest=(f"slack:{label}:closed" if closed  # the open month: read again every run
                            else f"slack:{label}:open:{int(self.clock() * 1000)}"),
                    metadata={"kind": "messages", "channel": channel_id, "month": label,
                              "start": start, "end": end, "modified_ms": min(end, now) * 1000})
            if self.files:
                yield from self._list_files(channel_id, window[0][1], seen_files)

    def _list_files(self, channel_id: str, since: int, seen: set[str]) -> Iterator[AssetRef]:
        page, pages = 1, 1
        while page <= pages:
            try:
                answer = self._call("files.list", channel=channel_id, ts_from=str(since),
                                    count="100", page=str(page))
            except (HttpStatus, SlackError) as exc:
                raise SourceError(_source_code(exc)) from None
            pages = int((answer.get("paging") or {}).get("pages") or 1)
            page += 1
            for item in answer.get("files") or []:
                file_id = str(item.get("id", ""))
                url = str(item.get("url_private_download") or "")
                name = (str(item.get("name") or "file").replace("/", "_").replace("\\", "_"))[:255]
                if not FILE_ID.match(file_id) or file_id in seen or not url:
                    continue
                seen.add(file_id)
                if not self._types.wanted(name, self.stats):
                    continue  # a type the extractors cannot read: counted, not listed
                self.stats["files"] += 1
                changed = item.get("updated") or item.get("created") or 0
                yield AssetRef(
                    locator=f"channels/{channel_id}/files/{file_id}/{name}", filename=name,
                    digest=f"{file_id}:{changed}:{item.get('size', '')}",
                    metadata={"kind": "file", "url": url, "size_bytes": int(item.get("size") or 0),
                              "modified_ms": int(changed) * 1000})

    def refs_for(self, locators: list[str]) -> list[AssetRef]:  # no change watch
        raise SourceError("watch_not_supported")

    # --- reading ----------------------------------------------------------------------
    def read(self, ref: AssetRef) -> bytes:
        if ref.metadata.get("kind") == "file":
            return self._download(ref)
        channel = str(ref.metadata.get("channel", ""))
        month = str(ref.metadata.get("month", ""))
        start, end = ref.metadata.get("start"), ref.metadata.get("end")
        if not (CHANNEL_ID.match(channel) and MONTH.match(month)
                and isinstance(start, int) and isinstance(end, int)):
            raise AssetReadError("read_failed")
        texts: list[str] = []
        try:
            # oldest and latest are exclusive: from the month's first microsecond
            messages = list(self._cursor_pages("conversations.history", "messages", channel=channel,
                                               oldest=f"{start - 1}.999999", latest=f"{end}.000000"))
            for message in reversed(messages):  # Slack answers newest first
                texts.append(str(message.get("text") or ""))
                ts = str(message.get("ts") or "")
                if message.get("reply_count") and message.get("thread_ts") == ts:
                    replies = list(self._cursor_pages("conversations.replies", "messages",
                                                      channel=channel, ts=ts))
                    texts += [str(r.get("text") or "") for r in replies if r.get("ts") != ts]
        except (HttpStatus, SlackError) as exc:
            raise _read_error(exc) from None
        texts = [t for t in texts if t.strip()]
        self.stats["messages"] += len(texts)
        lines = [json.dumps({"messages": len(texts)})]
        lines += [json.dumps({"text": t}, ensure_ascii=False) for t in texts]
        data = ("\n".join(lines) + "\n").encode("utf-8")
        if len(data) > MAX_BYTES:
            raise AssetReadError("file_size_limit")
        return data

    def _download(self, ref: AssetRef) -> bytes:
        if ref.metadata.get("size_bytes", 0) > MAX_BYTES:
            raise AssetReadError("file_size_limit")  # not downloaded
        data = capped(self.stream(ref))
        if len(data) > MAX_BYTES:
            raise AssetReadError("file_size_limit")  # larger than listed
        return data

    def stream(self, ref: AssetRef) -> Iterator[bytes]:
        """gap T135 (infra T5): a shared file's bytes a block at a time; past MAX_BYTES, a file
        of a streamed type is read in parts through the encrypted spool (jobs/files.py). A
        channel's month is built here from its messages, never streamed."""
        if ref.metadata.get("kind") != "file":
            raise AssetReadError("read_failed")
        url = str(ref.metadata.get("url", ""))
        files = urllib.parse.urlsplit(self.files_url)
        parts = urllib.parse.urlsplit(url)
        if (parts.scheme, parts.netloc.lower()) != (files.scheme, files.netloc.lower()):
            raise AssetReadError("read_failed")  # the token goes to Slack's file host only
        request = urllib.request.Request(url, headers={"Authorization": f"Bearer {self._bearer()}"})
        try:
            yield from self._http.stream(request)
        except HttpStatus as exc:
            raise _read_error(exc) from None


def _source_code(exc: HttpStatus | SlackError) -> str:
    if isinstance(exc, SlackError):
        if exc.name in AUTH_ERRORS:
            return "slack_auth_failed"
        return "slack_missing_scope" if exc.name == "missing_scope" else "slack_list_failed"
    return {0: "slack_unreachable", 401: "slack_auth_failed",
            403: "slack_auth_failed"}.get(exc.status, "slack_list_failed")


def _read_error(exc: HttpStatus | SlackError) -> Exception:
    if isinstance(exc, SlackError):
        if exc.name in AUTH_ERRORS:
            return SourceError("slack_auth_failed")
        return AssetReadError({"not_in_channel": "permission_denied", "missing_scope": "permission_denied",
                               "channel_not_found": "asset_vanished", "file_not_found": "asset_vanished",
                               "ratelimited": "throttled"}.get(exc.name, "read_failed"))
    if exc.status == 0:
        return SourceError("slack_unreachable")
    return AssetReadError({401: "permission_denied", 403: "permission_denied", 404: "asset_vanished",
                           429: "throttled", 503: "throttled"}.get(exc.status, "read_failed"))
