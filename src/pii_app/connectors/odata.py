"""OData v2 JSON reading, shared by the SAP connectors (gap T102, T103): S/4HANA's released APIs
(connectors/s4hana.py) and SuccessFactors (connectors/successfactors.py). Standard library only.

- One ODataService per service root (an https URL). Every request stays under it: the entity
  sets from the service document (GET <root>/?$format=json, d.EntitySets), an entity set's
  records (<root>/<set>?$format=json&$top=N), and its count (<root>/<set>/$count).
- Pages follow d.__next when the answer gives one, and only while it stays on the root's scheme,
  host and path (else AssetReadError next_link_unexpected: the credentials never leave the
  root). Without __next, $skip, until a short or empty page.
- The caller gives the Authorization header (Basic, or a bearer token it renews once on a 401)
  and the query every request carries (S/4HANA's sap-client).
- An entity set is read as a table through sql.rows_result. The columns are the first record's
  properties without __metadata and navigation properties (__deferred); a complex value or a
  list is one cell of JSON text; /Date(ms)/ becomes ISO 8601 text (UTC). No $metadata is read.
- Modes: sampled (the first sample_rows records: OData v2 has no random order), full (every
  page; refused past the extraction limit with sql_table_too_large, never cut short) and
  metadata_only (the property names of one record; no value is scanned).
- Errors are HttpStatus (connectors/http.py) or fixed codes, never a URL, a value or a key.
"""

import json
import re
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from ..extract.core import MAX_BYTES, MAX_CELLS
from ..schema import Document, ScanError
from .base import AssetReadError, SourceError
from .http import Http, HttpStatus
from .sql import name_candidates, rows_result

PAGE = 500  # records asked for per request
NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")  # entity set and property names
_DATE = re.compile(r"^/Date\((-?\d{1,15})([+-]\d{4})?\)/$")


class ODataService:
    """GETs under one OData v2 service root. authorization(renew) gives the Authorization
    header; on a 401 it is asked once more with renew=True, and None means it cannot renew."""

    def __init__(self, root: str, *, http: Http, authorization: Callable[[bool], str | None],
                 query: dict[str, str] | None = None):
        self.root = root.rstrip("/")
        self._parts = urllib.parse.urlsplit(self.root)
        self.http = http
        self.authorization = authorization
        self.query = dict(query or {})

    def url(self, path: str, **params: str) -> str:
        query = {**self.query, **params}
        encoded = urllib.parse.urlencode(query, safe="$")
        return f"{self.root}/{path}" + (f"?{encoded}" if encoded else "")

    def _inside(self, url: str) -> bool:
        """Whether url is under the root: same scheme and host (and port), its path below the
        root's, no dot segments."""
        parts = urllib.parse.urlsplit(url)
        path = parts.path
        return (parts.scheme.lower() == self._parts.scheme.lower()
                and parts.netloc.lower() == self._parts.netloc.lower()
                and (path + "/").startswith(self._parts.path + "/")
                and "/../" not in path + "/" and "/./" not in path + "/"
                and "%2e" not in path.lower() and not parts.fragment)

    def _send(self, url: str, accept: str) -> bytes:
        if not self._inside(url):
            raise AssetReadError("next_link_unexpected")
        renew = False
        while True:
            header = self.authorization(renew)
            if header is None:
                raise HttpStatus(401)
            request = urllib.request.Request(url, headers={"Authorization": header,
                                                           "Accept": accept})
            try:
                return self.http.send(request)
            except HttpStatus as exc:
                if exc.status != 401 or renew:
                    raise
                renew = True

    def get_json(self, url: str) -> Any:
        body = self._send(url, "application/json")
        if len(body) > MAX_BYTES:
            raise HttpStatus(1)  # cut at the size cap: not the whole answer
        try:
            return json.loads(body)
        except ValueError:
            raise HttpStatus(1) from None

    # --- the service --------------------------------------------------------------------
    def entity_sets(self) -> list[str]:
        """The service document's entity set names (those safe to put in a URL)."""
        data = self.get_json(self.url("", **{"$format": "json"}))
        d = data.get("d") if isinstance(data, dict) else None
        sets = d.get("EntitySets") if isinstance(d, dict) else None
        if not isinstance(sets, list):
            raise HttpStatus(1)
        return [name for name in sets if isinstance(name, str) and NAME.match(name)]

    def count(self, name: str) -> int | None:
        """<set>/$count, or None when the service does not count this set."""
        try:
            body = self._send(self.url(f"{name}/$count"), "text/plain")
        except HttpStatus as exc:
            if exc.status in (400, 404, 405, 501):
                return None
            raise
        text = body[:32].decode("ascii", "replace").strip()
        return int(text) if text.isdigit() else None

    def records(self, name: str, want: int | None, width: int = 0) -> list[dict[str, Any]]:
        """Up to want records of an entity set (None: every one), in the server's order. With
        a width, a read past MAX_CELLS is refused (ScanError sql_table_too_large)."""
        records: list[dict[str, Any]] = []
        asked = _size(want, 0)
        url: str | None = self._page_url(name, 0, asked)
        server_paging = False
        while url is not None:
            page, following = self._page(url)
            records.extend(page)
            if width and len(records) * width > MAX_CELLS:
                raise ScanError("sql_table_too_large")
            if want is not None and len(records) >= want:
                return records[:want]
            if following is not None:
                server_paging = True
                link = self._next(following, url)
                if link == url:
                    raise AssetReadError("next_link_unexpected")  # the same page again
                url = link
            elif not server_paging and page and len(page) >= asked:
                asked = _size(want, len(records))
                url = self._page_url(name, len(records), asked)
            else:
                url = None
        return records

    def _page_url(self, name: str, skip: int, top: int) -> str:
        params = {"$format": "json", "$top": str(top)}
        if skip:
            params["$skip"] = str(skip)
        return self.url(name, **params)

    def _page(self, url: str) -> tuple[list[dict[str, Any]], str | None]:
        data = self.get_json(url)
        d = data.get("d") if isinstance(data, dict) else None
        following = None
        if isinstance(d, dict):
            results = d.get("results")
            following = d.get("__next")
        else:
            results = d  # the older shape: d is the list itself
        if not isinstance(results, list) or not all(isinstance(r, dict) for r in results):
            raise HttpStatus(1)
        if following is not None and not isinstance(following, str):
            raise HttpStatus(1)
        return results, following or None

    def _next(self, link: str, current: str) -> str:
        """The next page's URL: under the root, carrying $format=json and the service's query."""
        absolute = urllib.parse.urljoin(current, link)
        if not self._inside(absolute):
            raise AssetReadError("next_link_unexpected")
        query = urllib.parse.urlsplit(absolute).query
        have = {key for key, _ in urllib.parse.parse_qsl(query, keep_blank_values=True)}
        missing = {k: v for k, v in {"$format": "json", **self.query}.items() if k not in have}
        if not missing:
            return absolute
        return absolute + ("&" if query else "?") + urllib.parse.urlencode(missing, safe="$")


def _size(want: int | None, read: int) -> int:
    return PAGE if want is None else max(1, min(PAGE, want - read))


# --- records as rows --------------------------------------------------------------------

def _navigation(value: Any) -> bool:
    return isinstance(value, dict) and "__deferred" in value


def columns_of(record: dict[str, Any]) -> list[str]:
    """A record's properties: no __metadata, no navigation property, names safe to show."""
    return [key for key, value in record.items()
            if not key.startswith("__") and NAME.match(key) and not _navigation(value)]


def iso_date(text: str) -> str:
    """/Date(1700000000000)/ (or with an offset, /Date(...+0060)/) as ISO 8601 in UTC; the
    milliseconds are UTC either way. Any other text as it is."""
    match = _DATE.match(text)
    if not match:
        return text
    ms = int(match.group(1))
    try:
        moment = datetime.fromtimestamp(ms / 1000, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return text
    return moment.isoformat(timespec="milliseconds" if ms % 1000 else "seconds").replace("+00:00", "Z")


def _plain(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()
                if not k.startswith("__") and not _navigation(v)}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return iso_date(value) if isinstance(value, str) else value


def cell(value: Any) -> Any:
    """A property's value as a cell: dates as ISO text, a complex value or a list as JSON text
    (without __metadata or navigation), so its parts are scanned too."""
    if isinstance(value, (dict, list)):
        return json.dumps(_plain(value), ensure_ascii=False)
    return iso_date(value) if isinstance(value, str) else value


def scan_set(service: ODataService, name: str, *, mode: str, sample_rows: int,
             mask: Callable[[str], str], retention_rules: list[Any],
             now_ms: int) -> tuple[list[Document], str, dict[str, Any]]:
    """(documents, coverage, extra metadata) for one entity set, as SqlConnector.scan."""
    first = service.records(name, 1)
    columns = columns_of(first[0]) if first else []
    extra: dict[str, Any] = {"columns": len(columns),
                             "column_names": sorted(mask(c) for c in columns)}
    if mode == "metadata_only":
        candidates = [{"column": mask(c), "entity": entity}
                      for c in columns for entity in name_candidates(c)]
        return [], "metadata_only", {**extra, "name_based_candidates": candidates}
    if not columns:
        return [], "full", {**extra, "rows_total": 0}
    total = service.count(name)
    if total is not None:
        to_read = total if mode == "full" else min(total, sample_rows)
        if to_read * len(columns) > MAX_CELLS:
            raise ScanError("sql_table_too_large")  # refused before reading
    records = service.records(name, None if mode == "full" else sample_rows, len(columns))
    rows = [tuple(cell(record.get(c)) for c in columns) for record in records]
    # without a count, the rows read are the total, estimated
    return rows_result([(c, "TEXT") for c in columns], rows,
                       total if total is not None else len(rows), total is None, "full", extra,
                       mask=mask, retention_rules=retention_rules, now_ms=now_ms)


# --- fixed codes ------------------------------------------------------------------------

def source_error(prefix: str, exc: HttpStatus) -> SourceError:
    """The source's code for a failed listing or sign-in, from the HTTP status."""
    return SourceError({0: f"{prefix}_unreachable", 401: f"{prefix}_auth_failed",
                        403: f"{prefix}_forbidden", 429: f"{prefix}_throttled",
                        503: f"{prefix}_throttled"}.get(exc.status, f"{prefix}_list_failed"))


def read_error(prefix: str, exc: HttpStatus) -> Exception:
    """One entity set's failure; a lost connection or sign-in is the source's."""
    if exc.status in (0, 401):
        return source_error(prefix, exc)
    return AssetReadError({403: "permission_denied", 404: "asset_vanished",
                           429: "throttled", 503: "throttled"}.get(exc.status, "sql_read_failed"))
