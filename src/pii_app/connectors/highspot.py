"""Highspot content through its REST API v1.0 (gap T100). Standard library only (no extra).

Highspot publishes no public API reference. The requests here follow a working open-source
client (Onyx's Highspot connector, onyx-dot-app/onyx backend/onyx/connectors/highspot, merged
2025-03): HTTP Basic with the API key and secret (Settings, Developer, Basics) on the
instance's API host (https://api-su2.highspot.com/v1.0 and the like), lists under
"collection", paged with start/limit. Not yet run against a real instance.

- Listing: the spots the API user may view (spots?right=view), matched by title with
  include/exclude (titles are used for matching only; locators carry ids); the items of each
  (items?spot=<id>), each item once however many spots hold it; an item's details
  (items/<id>) when the list leaves out its file name, type or dates.
- An item is an asset when it holds a file the API user may download, of a type the extractors
  read: spots/<spot id>/<item id>/<file name>. Web links and items without a file
  (items_without_file), items the user may not download (items_not_downloadable) and other
  types are counted, not listed. The change token is the item's date_updated, so an unchanged
  item is skipped.
- The content (items/<id>/content) is downloaded with the credentials from the API host only; a
  redirect (to file storage) is followed once, without them, to https only.
- api_url must be https on a highspot.com host, so the key and secret go nowhere else; redirects
  are never followed with them (connectors/http.py); 429 is waited out.
- Errors carry fixed codes, never the key, the secret, names or values.
"""

import base64
import fnmatch
import json
import re
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any, cast

from ..extract.core import MAX_BYTES
from .base import AssetReadError, AssetRef, Selection, SourceError, read_secret
from .http import LOCAL_HOSTS, Http, HttpStatus, check_endpoint

ITEM_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
PAGE = 100
DETAILS = ("content_name", "content_type", "can_download", "date_updated")
REDIRECTS = (301, 302, 303, 307, 308)


def check_api_url(api_url: str) -> str:
    """The API URL without a trailing slash: https on a highspot.com host (plain http only on
    this machine, for tests)."""
    url = check_endpoint(api_url, "highspot_endpoint_not_https")
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if not (host == "highspot.com" or host.endswith(".highspot.com") or host in LOCAL_HOSTS):
        raise SourceError("highspot_host_unexpected")
    return url


class HighspotConnector:
    kind = "highspot"

    def __init__(self, *, api_url: str, client_key: str, client_secret_secret: str,
                 include: list[str] | None = None, exclude: list[str] | None = None,
                 sleep: Callable[[float], None] | None = None):
        self.api_url = check_api_url(api_url)
        self.client_key, self.client_secret_secret = client_key, client_secret_secret
        self.include = include if include is not None else ["*"]
        self.exclude = exclude or []
        self.stats = {"spots": 0, "items": 0, "items_without_file": 0,
                      "items_not_downloadable": 0, "throttled_retries": 0}
        self._http = Http(self.stats, sleep)
        self._types = Selection(None, None)  # files the extractors read; the rest counted
        self._auth: str | None = None

    # --- HTTP -------------------------------------------------------------------------
    def _authorization(self) -> str:
        if self._auth is None:
            secret = read_secret(self.client_secret_secret, "highspot_secret_unreadable")
            pair = f"{self.client_key}:{secret}".encode()
            self._auth = "Basic " + base64.b64encode(pair).decode()
        return self._auth

    def _request(self, path: str, params: dict[str, str] | None = None) -> urllib.request.Request:
        query = f"?{urllib.parse.urlencode(params)}" if params else ""
        return urllib.request.Request(f"{self.api_url}/{path}{query}", headers={
            "Authorization": self._authorization(), "Accept": "application/json"})

    def _get(self, path: str, **params: str) -> dict[str, Any]:
        try:
            data = json.loads(self._http.send(self._request(path, params)))
        except ValueError:
            raise HttpStatus(1) from None  # not JSON (or cut at the size cap)
        if not isinstance(data, dict):
            raise HttpStatus(1)
        return cast(dict[str, Any], data)

    def _collection(self, path: str, **params: str) -> Iterator[dict[str, Any]]:
        """Every entry of a start/limit-paged list, until a page is empty, short, or repeats."""
        start, seen = 0, set[str]()
        while True:
            page = self._get(path, **params, start=str(start), limit=str(PAGE)).get("collection")
            if not isinstance(page, list):
                raise HttpStatus(1)  # not the shape this client knows: fail, never list nothing
            fresh = [e for e in page if isinstance(e, dict) and str(e.get("id")) not in seen]
            seen.update(str(e.get("id")) for e in fresh)
            yield from fresh
            if len(page) < PAGE or not fresh:
                return
            start += PAGE

    # --- listing ----------------------------------------------------------------------
    def _selected(self, title: str) -> bool:
        def matches(patterns: list[str]) -> bool:  # spot titles ignore case
            return any(fnmatch.fnmatch(title.lower(), p.lower()) for p in patterns)

        return matches(self.include) and not matches(self.exclude)

    def list_assets(self) -> Iterator[AssetRef]:
        try:
            spots = list(self._collection("spots", right="view"))
        except HttpStatus as exc:
            raise SourceError(_source_code(exc)) from None
        seen: set[str] = set()
        for spot in sorted(spots, key=lambda s: str(s.get("id", ""))):
            spot_id = str(spot.get("id", ""))
            if not ITEM_ID.match(spot_id) or not self._selected(str(spot.get("title") or "")):
                continue
            self.stats["spots"] += 1
            try:
                items = list(self._collection("items", spot=spot_id))
            except HttpStatus as exc:
                raise SourceError(_source_code(exc)) from None
            for item in items:
                item_id = str(item.get("id", ""))
                if not ITEM_ID.match(item_id) or item_id in seen:
                    continue
                seen.add(item_id)
                ref = self._asset(spot_id, item_id, item)
                if ref is not None:
                    yield ref

    def _asset(self, spot_id: str, item_id: str, item: dict[str, Any]) -> AssetRef | None:
        details = item
        if not all(key in item for key in DETAILS):
            try:
                details = self._get(f"items/{item_id}")
            except HttpStatus as exc:
                if exc.status in (404, 410):
                    return None  # gone since the list was read
                raise SourceError(_source_code(exc)) from None
        name = str(details.get("content_name") or "").replace("/", "_").replace("\\", "_")[:255]
        if details.get("content_type") == "WebLink" or not name:
            self.stats["items_without_file"] += 1
            return None
        if not details.get("can_download"):
            self.stats["items_not_downloadable"] += 1
            return None
        if not self._types.wanted(name, self.stats):
            return None  # a type the extractors cannot read: counted
        self.stats["items"] += 1
        updated = str(details.get("date_updated") or details.get("date_added") or "")
        metadata: dict[str, Any] = {"kind": "file", "item": item_id}
        try:
            metadata["modified_ms"] = int(datetime.fromisoformat(updated).timestamp() * 1000)
        except ValueError:
            pass  # unknown: retention reports clock_unavailable, not 1970
        return AssetRef(locator=f"spots/{spot_id}/{item_id}/{name}", filename=name,
                        digest=f"{item_id}:{updated}", metadata=metadata)

    def refs_for(self, locators: list[str]) -> list[AssetRef]:  # no change watch
        raise SourceError("watch_not_supported")

    # --- reading ----------------------------------------------------------------------
    def read(self, ref: AssetRef) -> bytes:
        item_id = str(ref.metadata.get("item", ""))
        if not ITEM_ID.match(item_id):
            raise AssetReadError("read_failed")
        try:
            try:
                data = self._http.send(self._request(f"items/{item_id}/content"))
            except HttpStatus as exc:
                location = exc.headers.get("Location") if exc.status in REDIRECTS else None
                if not location:
                    raise
                parts = urllib.parse.urlsplit(location)
                if parts.scheme != "https" and parts.hostname not in LOCAL_HOSTS:
                    raise AssetReadError("read_failed") from None
                data = self._http.send(urllib.request.Request(location))  # without the credentials
        except HttpStatus as exc:
            if exc.status in (0, 401):
                raise SourceError(_source_code(exc)) from None
            raise AssetReadError({403: "permission_denied", 404: "asset_vanished",
                                  410: "asset_vanished", 429: "throttled",
                                  503: "throttled"}.get(exc.status, "read_failed")) from None
        if len(data) > MAX_BYTES:
            raise AssetReadError("file_size_limit")
        return data


def _source_code(exc: HttpStatus) -> str:
    return {0: "highspot_unreachable", 401: "highspot_auth_failed",
            403: "highspot_forbidden"}.get(exc.status, "highspot_list_failed")
