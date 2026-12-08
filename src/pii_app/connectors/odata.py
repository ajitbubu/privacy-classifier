"""OData JSON reading, shared by the SAP connectors (gap T102, T103): S/4HANA's released APIs
(connectors/s4hana.py) and SuccessFactors (connectors/successfactors.py). Standard library only.

- One ODataService per service root (an https URL). Every request stays under it: V2 service
  documents use `d.EntitySets` and `$format=json`; V4 service documents use `value`. Entity
  records use the version-specific response envelope and `$count` is requested when supported.
- Pages follow V2 `d.__next` or V4 `@odata.nextLink`/`@nextLink` only while the URL stays on the
  root's scheme, host and path (else AssetReadError next_link_unexpected: credentials never leave
  the root). V4 continuation links are opaque. When bounded EDMX exposes key fields, `$orderby`
  uses those fields; V2 continuation links must preserve the order. Without a server continuation,
  `$skip` is used until a short or empty page.
- The caller gives the Authorization header (Basic, or a bearer token it renews once on a 401)
  and the query every request carries (S/4HANA's sap-client).
- A bounded EDMX response supplies declared property metadata and keys when available. An entity
  set is read as a table through sql.rows_result. The columns are the first record's
  properties without __metadata and navigation properties (__deferred); a complex value or a
  list is one cell of JSON text; /Date(ms)/ becomes ISO 8601 text (UTC).
- Modes: sampled (the first sample_rows records; no random ordering is promised), full (every
  page; refused past the extraction limit with sql_table_too_large, never cut short) and
  metadata_only (the property names of one record; no value is scanned).
- Errors are HttpStatus (connectors/http.py) or fixed codes, never a URL, a value or a key.
"""

from __future__ import annotations

import hashlib
import json
import re
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from xml.etree.ElementTree import Element  # the type only: parsing is defusedxml's

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from ..extract.core import MAX_BYTES, MAX_CELLS
from ..schema import Document, RecordIdentity, ScanError
from .base import AssetReadError, Part, Parts, SourceError
from .http import Http, HttpStatus
from .sql import name_candidates, rows_result

PAGE = 500  # records asked for per request
NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")  # entity set and property names
_DATE = re.compile(r"^/Date\((-?\d{1,15})([+-]\d{4})?\)/$")


class ODataService:
    """GETs under one OData service root. authorization(renew) gives the Authorization
    header; on a 401 it is asked once more with renew=True, and None means it cannot renew."""

    def __init__(self, root: str, *, http: Http, authorization: Callable[[bool], str | None],
                 query: dict[str, str] | None = None, version: str = "v2"):
        if version not in {"v2", "v4"}:
            raise ValueError("odata_version_unsupported")
        self.version = version
        self.root = root.rstrip("/")
        self._parts = urllib.parse.urlsplit(self.root)
        self.http = http
        self.authorization = authorization
        self.query = dict(query or {})
        self._schema_cache: dict[str, list[dict[str, Any]] | None] = {}
        self._metadata: Element | None = None
        self._metadata_read = False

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
            headers = {"Authorization": header, "Accept": accept}
            if self.version == "v4":
                headers.update({"OData-Version": "4.0", "OData-MaxVersion": "4.0"})
            request = urllib.request.Request(url, headers=headers)
            try:
                return self.http.send(request)
            except HttpStatus as exc:
                if exc.status != 401 or renew:
                    raise
                self.http.stats["auth_renewals"] = self.http.stats.get("auth_renewals", 0) + 1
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
        params = {"$format": "json"} if self.version == "v2" else {}
        data = self.get_json(self.url("", **params))
        if self.version == "v4":
            sets = data.get("value") if isinstance(data, dict) else None
            if not isinstance(sets, list):
                raise HttpStatus(1)
            return [entry["name"] for entry in sets if isinstance(entry, dict)
                    and entry.get("kind") == "EntitySet"
                    and isinstance(entry.get("name"), str) and NAME.match(entry["name"])]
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

    def _metadata_root(self) -> Element | None:
        """The service's $metadata (EDMX), read and parsed once per service; None when the
        service has none. sap R5: parsed with defusedxml, DTDs forbidden (any encoding), so no
        entity is ever expanded."""
        if self._metadata_read:
            return self._metadata
        try:
            body = self._send(self.url("$metadata"), "application/xml")
        except HttpStatus as exc:
            if exc.status in (400, 404, 405, 501):
                self._metadata_read = True
                return None
            raise
        if len(body) > MAX_BYTES:
            raise AssetReadError("odata_metadata_invalid")
        try:
            root: Element = ElementTree.fromstring(body, forbid_dtd=True)
        except (DefusedXmlException, ElementTree.ParseError, ValueError):
            raise AssetReadError("odata_metadata_invalid") from None
        self._metadata, self._metadata_read = root, True
        return root

    def schema(self, name: str) -> list[dict[str, Any]] | None:
        """Read the declared OData properties for an entity set from bounded EDMX.

        A missing/unsupported metadata endpoint returns None so older gateways retain the
        existing sample-based behavior.
        """
        if name in self._schema_cache:
            return self._schema_cache[name]
        root = self._metadata_root()
        if root is None:
            self._schema_cache[name] = None
            return None
        try:
            sets = {node.attrib.get("Name"): node.attrib.get("EntityType")
                    for node in root.iter() if _local(node.tag) == "EntitySet"}
            qualified = sets.get(name)
            if not qualified:
                self._schema_cache[name] = None
                return None
            namespace, _, type_name = qualified.rpartition(".")
            schemas = [node for node in root.iter() if _local(node.tag) == "Schema"]
            schema = next((node for node in schemas
                           if node.attrib.get("Namespace") == namespace), None)
            matches = [node for node in (schema if schema is not None else root).iter()
                       if _local(node.tag) == "EntityType"
                       and node.attrib.get("Name") == type_name]
            entity_type = matches[0] if len(matches) == 1 else None
            if entity_type is None:
                self._schema_cache[name] = None
                return None
            keys = {ref.attrib["Name"] for node in entity_type if _local(node.tag) == "Key"
                    for ref in node if _local(ref.tag) == "PropertyRef"
                    and "Name" in ref.attrib}
            result = [{"name": prop.attrib["Name"], "type": prop.attrib.get("Type", ""),
                     "nullable": prop.attrib.get("Nullable", "true").lower() != "false",
                     "max_length": prop.attrib.get("MaxLength"),
                     "primary_key": prop.attrib["Name"] in keys}
                    for prop in entity_type if _local(prop.tag) == "Property"
                    and NAME.match(prop.attrib.get("Name", ""))]
            self._schema_cache[name] = result
            return result
        except (KeyError, ValueError):
            raise AssetReadError("odata_metadata_invalid") from None

    def records(self, name: str, want: int | None, width: int = 0,
                order_by: list[str] | None = None) -> list[dict[str, Any]]:
        """Up to want records (None: every one), optionally ordered by declared key fields.
        With a width, a read past MAX_CELLS is refused (ScanError sql_table_too_large)."""
        return self.records_with_pages(name, want, width, order_by)[0]

    def records_with_pages(self, name: str, want: int | None, width: int = 0,
                           order_by: list[str] | None = None
                           ) -> tuple[list[dict[str, Any]], int]:
        """Return bounded records and the number of provider pages used."""
        records: list[dict[str, Any]] = []
        page_count = 0
        for page in self.pages(name, want, width, order_by=order_by):
            page_count += 1
            records.extend(page)
            if width and len(records) * width > MAX_CELLS:
                raise ScanError("sql_table_too_large")
        return records, page_count

    def pages(self, name: str, want: int | None = None, width: int = 0,
              page_size: int | None = None, order_by: list[str] | None = None
              ) -> Iterator[list[dict[str, Any]]]:
        """Yield bounded pages while following only provider links under this service root."""
        for page, _ in self.page_stream(name, want, width, page_size=page_size,
                                        order_by=order_by):
            yield page

    def page_stream(self, name: str, want: int | None = None, width: int = 0,
                    page_size: int | None = None, start_url: str | None = None,
                    order_by: list[str] | None = None, window_left: int | None = None,
                    position: dict[str, int | None] | None = None
                    ) -> Iterator[tuple[list[dict[str, Any]], str | None]]:
        """Yield each bounded page with the URL for the next page, if any.

        The continuation is sensitive provider state. Callers must seal it before persisting.
        position, when given, is set before each yield to "left": the rows our $top window may
        still give after this page (None when unknown). window_left resumes a server cursor
        with it. A resumed read never counts rows: where its window ends and more rows may
        follow, it raises WindowEndedOnResume (sap R9, the user 2026-12-07: "Restart that
        entity set").
        """
        page_size = page_size or PAGE
        read = 0
        asked = _size(want, 0, page_size)
        # sap R6 (review B2): a server may page inside our $top window with links of its own;
        # the rows that window may still give, so a full window that ends without a link goes
        # on with $skip instead of ending the read short
        left: int | None = asked
        order = ",".join(order_by or ())
        url: str | None = start_url or self._page_url(name, 0, asked, order)
        if start_url is not None and not self._inside(start_url):
            raise AssetReadError("next_link_unexpected")
        server_paging = False
        if start_url is not None:
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(start_url).query))
            if order and self.version == "v2" \
                    and query.get("$orderby", "").replace(" ", "") != order.replace(" ", ""):
                raise AssetReadError("odata_ordering_not_preserved")
            try:
                read = max(0, int(query.get("$skip", "0")))
            except ValueError:
                raise AssetReadError("odata_checkpoint_unreadable") from None
            # sap R6: a cursor without $skip is the server's own (__next, $skiptoken, a V4
            # nextLink), so the read stays on server paging: a full last page with no link ends
            # it, never a $skip from 0 that would read earlier pages again.
            server_paging = "$skip" not in query
            if server_paging:  # sap R6 (review B2): what the cursor's window may still give
                left = window_left
            else:
                try:
                    left = int(query.get("$top", asked))
                except ValueError:
                    raise AssetReadError("odata_checkpoint_unreadable") from None
        last_page: str | None = None
        window_first: str | None = None  # the first page of the last window we asked for
        ours = start_url is None or not server_paging  # this URL is one we built ($skip/$top)
        resumed = start_url is not None and server_paging  # from a kept server cursor
        while url is not None:
            page, following = self._page(url)
            if width and len(page) * width > MAX_CELLS:
                raise ScanError("sql_table_too_large")
            if page and ((not following and not server_paging) or ours):
                fingerprint = hashlib.sha256(json.dumps(
                    page, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                    default=str).encode()).hexdigest()
                if not following and not server_paging:
                    if fingerprint == last_page:
                        raise AssetReadError("odata_page_repeated")
                    last_page = fingerprint
                if ours:  # a server that ignores $skip answers every window with its first page
                    if fingerprint == window_first:
                        raise AssetReadError("odata_page_repeated")
                    window_first = fingerprint
            ours = False
            if left is not None:
                left -= len(page)
            if following is not None:
                server_paging = True
                link = self._next(following, url)
                if link == url:
                    raise AssetReadError("next_link_unexpected")  # the same page again
                # OData V4 continuation links are opaque and must be used as supplied. The
                # server owns preservation of the original query options (including ordering).
                if order and self.version == "v2":
                    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(link).query))
                    if query.get("$orderby", "").replace(" ", "") != order.replace(" ", ""):
                        raise AssetReadError("odata_ordering_not_preserved")
                next_url: str | None = link
            elif resumed and page and (left is None or left == 0):
                # sap R9 (review R4-B1; the user, 2026-12-07: "Restart that entity set"): a
                # resumed read's window ended where more rows may follow (or where it is not
                # known whether they do). Going on would take $skip from a count kept across
                # runs, which lands late after a delete; a $skip offset is never kept, so the
                # entity set is read again from page one.
                raise WindowEndedOnResume
            elif page and ((not server_paging and len(page) >= asked)
                           or (server_paging and left == 0)):
                # sap R6: the next $top counts this page too, so a sample asks for no more
                # records than it still needs. Review B2: a window the server paged and filled
                # exactly ends without a link; more rows may follow it, so $skip goes on from
                # here, within this one read only. A server that gave more than our $top
                # ignores it: its links were the whole read.
                server_paging = False
                asked = left = _size(want, read + len(page), page_size)
                next_url = self._page_url(name, read + len(page), asked, order)
                ours = True
            else:
                next_url = None
            if want is not None and read + len(page) >= want:
                next_url = None
                page = page[:max(0, want - read)]
            if position is not None:
                position.update(left=left)
            if page:
                yield page, next_url
            read += len(page)
            url = next_url

    def _page_url(self, name: str, skip: int, top: int, order_by: str = "") -> str:
        params = {"$top": str(top)}
        if self.version == "v2":
            params["$format"] = "json"
        if skip:
            params["$skip"] = str(skip)
        if order_by:
            params["$orderby"] = order_by
        return self.url(name, **params)

    def _page(self, url: str) -> tuple[list[dict[str, Any]], str | None]:
        data = self.get_json(url)
        if self.version == "v4":
            results = data.get("value") if isinstance(data, dict) else None
            following = ((data.get("@odata.nextLink") or data.get("@nextLink"))
                         if isinstance(data, dict) else None)
            if not isinstance(results, list) or not all(isinstance(r, dict) for r in results):
                raise HttpStatus(1)
            if following is not None and not isinstance(following, str):
                raise HttpStatus(1)
            return results, following or None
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
        """Validate a provider continuation; V4 links are opaque and returned unchanged."""
        absolute = urllib.parse.urljoin(current, link)
        if not self._inside(absolute):
            raise AssetReadError("next_link_unexpected")
        if self.version == "v4":
            return absolute
        query = urllib.parse.urlsplit(absolute).query
        have = {key for key, _ in urllib.parse.parse_qsl(query, keep_blank_values=True)}
        required = {**({"$format": "json"} if self.version == "v2" else {}), **self.query}
        missing = {k: v for k, v in required.items() if k not in have}
        if not missing:
            return absolute
        return absolute + ("&" if query else "?") + urllib.parse.urlencode(missing, safe="$")


class WindowEndedOnResume(Exception):
    """sap R9: a resumed read reached its $top window's end where more rows may follow;
    ODataParts reads the entity set again from page one."""


def _resume_state(cursor: str | None) -> tuple[str | None, int | None]:
    """A sealed cursor's (URL, rows its $top window may still give; None when unknown).
    Review B2, R4-B1: the window is kept so a resumed read can tell its entity's end from a
    filled window; never a row count (sap R9). One kept before that is its URL alone."""
    if cursor is None or not cursor.startswith("{"):
        return cursor, None
    try:
        state = json.loads(cursor)
    except ValueError:
        raise AssetReadError("odata_checkpoint_unreadable") from None
    url, left = (state.get("url"), state.get("left")) if isinstance(state, dict) else (None, None)
    if not isinstance(url, str) or not (left is None or (isinstance(left, int)
                                                         and not isinstance(left, bool))):
        raise AssetReadError("odata_checkpoint_unreadable")
    return url, left


def offset_cursor(url: str) -> bool:
    """Whether a continuation URL counts rows ($skip) rather than carrying a server cursor."""
    return "$skip" in dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))


def _size(want: int | None, read: int, page_size: int = PAGE) -> int:
    return page_size if want is None else max(1, min(page_size, want - read))


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _field_metadata(schema: list[dict[str, Any]], columns: list[str],
                    mask: Callable[[str], str]) -> dict[str, Any]:
    selected = [field for field in schema if field["name"] in columns]
    result: dict[str, Any] = {
        "column_types": {mask(field["name"]): field["type"] for field in selected},
        "column_nullable": {mask(field["name"]): field["nullable"] for field in selected},
        "column_primary_key": {mask(field["name"]): field["primary_key"] for field in selected},
    }
    lengths = {mask(field["name"]): field["max_length"] for field in selected
               if field["max_length"] is not None}
    if lengths:
        result["column_max_length"] = lengths
    return result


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
             now_ms: int, checkpoint: str | None = None,
             checkpoint_key: Any = None, checkpoint_context: str | None = None,
             start_part: int = 0, read_prefix: str = "s4hana",
             record_fingerprinter: Callable[[list[tuple[str, Any]]], RecordIdentity] | None = None
             ) -> tuple[list[Document] | ODataParts, str, dict[str, Any]]:
    """(documents or bounded OData parts, coverage, metadata) for one entity set."""
    if mode == "metadata_only":
        schema = service.schema(name)
        if schema is not None:
            columns = [field["name"] for field in schema]
            schema_extra = {"columns": len(columns), "column_names": sorted(mask(c) for c in columns),
                            **_field_metadata(schema, columns, mask)}
            candidates = [{"column": mask(c), "entity": entity}
                          for c in columns for entity in name_candidates(c)]
            return [], "metadata_only", {**schema_extra, "name_based_candidates": candidates}
        # sap R14: no $metadata, no column names read: never "Column names only" with none
        return [], "partial:metadata_unavailable", {"columns": 0, "column_names": [],
                                                     "metadata_unavailable": True,
                                                     "name_based_candidates": []}
    try:
        schema = service.schema(name)
    except HttpStatus:
        schema = None
    first = service.records(name, 1)
    columns = columns_of(first[0]) if first else []
    if not columns and schema is not None:
        columns = [field["name"] for field in schema]
    extra: dict[str, Any] = {"columns": len(columns),
                             "column_names": sorted(mask(c) for c in columns)}
    if schema is not None:
        extra.update(_field_metadata(schema, columns, mask))
    key_columns = [field["name"] for field in schema or [] if field.get("primary_key")]
    extra["record_identity_available"] = bool(key_columns and record_fingerprinter)
    extra["stable_key_ordering"] = bool(key_columns)
    if not columns:
        return [], "full", {**extra, "rows_total": 0}
    total = service.count(name)
    if total is not None:
        to_read = total if mode == "full" else min(total, sample_rows)
        if to_read * len(columns) > MAX_CELLS:
            if mode == "full":
                # sap R6: commit large entities in bounded pages through the shared runner.
                return ODataParts(service, name, columns, total, extra, mask,
                                  retention_rules, now_ms, checkpoint, checkpoint_key,
                                  checkpoint_context, start_part, read_prefix, key_columns,
                                  record_fingerprinter, service.http.stats), "partial:odata_no_snapshot", {}
            raise ScanError("sql_table_too_large")
    elif mode == "full":
        # Some services do not expose $count; their complete read can still be page-bounded.
        return ODataParts(service, name, columns, None, extra, mask,
                          retention_rules, now_ms, checkpoint, checkpoint_key,
                          checkpoint_context, start_part, read_prefix, key_columns,
                          record_fingerprinter, service.http.stats), "partial:odata_no_snapshot", {}
    records, page_count = service.records_with_pages(
        name, None if mode == "full" else sample_rows, len(columns), order_by=key_columns)
    rows = [tuple(cell(record.get(c)) for c in columns) for record in records]
    identities, missing = _record_identities(records, key_columns, record_fingerprinter)
    extra["records_without_identity"] = missing
    whole = "partial:odata_no_snapshot" if mode == "full" and page_count > 1 else "full"
    if whole.startswith("partial:"):
        extra["consistency"] = "best_effort"
    # without a count, the rows read are the total, estimated
    return rows_result([(c, "TEXT") for c in columns], rows,
                       total if total is not None else len(rows), total is None, whole, extra,
                       mask=mask, retention_rules=retention_rules, now_ms=now_ms,
                       record_identities=identities)


def _record_identities(records: list[dict[str, Any]], key_columns: list[str],
                       fingerprinter: Callable[[list[tuple[str, Any]]], RecordIdentity] | None
                       ) -> tuple[list[RecordIdentity | None], int]:
    if not key_columns or fingerprinter is None:
        return [None] * len(records), len(records)
    identities: list[RecordIdentity | None] = []
    for record in records:
        values = [(column, record.get(column)) for column in key_columns]
        identity = fingerprinter(values) if all(value is not None for _, value in values) else None
        identities.append(identity)
    return identities, sum(identity is None for identity in identities)


@dataclass
class ODataParts(Parts):
    """A full entity set read as bounded pages. Pages are not a source snapshot."""
    service: ODataService
    name: str
    columns: list[str]
    total: int | None
    extra: dict[str, Any]
    mask: Callable[[str], str]
    retention_rules: list[Any]
    now_ms: int
    checkpoint: str | None = None
    checkpoint_key: Any = None
    checkpoint_context: str | None = None
    start_part: int = 0
    read_prefix: str = "s4hana"
    key_columns: list[str] | None = None
    record_fingerprinter: Callable[[list[tuple[str, Any]]], RecordIdentity] | None = None
    stats: dict[str, int] | None = None
    snapshot = False
    counted = ("rows_read", "null_cells", "records_without_identity")

    def __post_init__(self) -> None:
        self.appended = self.start_part > 0
        self.restarted = False
        self.cursor_answered = False

    @property
    def size(self) -> int:
        return max(1, min(PAGE, MAX_CELLS // max(1, len(self.columns) + 1)))

    @property
    def expected(self) -> int:
        if self.total is None:
            return 1
        return max(1, -(-self.total // self.size))

    def coverage(self) -> str:
        return "partial:odata_no_snapshot"

    def metadata(self) -> dict[str, Any]:
        return {**self.extra, "rows_total": self.total,
                "rows_total_estimated": self.total is None,
                "consistency": "best_effort"}

    def table_sample(self) -> tuple[list[Document], dict[str, Any]]:
        """A bounded sample used by the shared table-column resolver."""
        sample_size = min(PAGE, 1000, max(1, MAX_CELLS // (len(self.columns) + 1) - 1))
        try:
            records = self.service.records(self.name, sample_size, len(self.columns),
                                           order_by=self.key_columns)
        except HttpStatus as exc:
            raise read_error(self.read_prefix, exc) from None
        rows = [tuple(cell(record.get(column)) for column in self.columns) for record in records]
        documents, _, extra = rows_result(
            [(column, "TEXT") for column in self.columns], rows,
            self.total if self.total is not None else len(rows), self.total is None,
            "full", {}, mask=self.mask, retention_rules=[], now_ms=0)
        return documents, extra

    def _page_parts(self, cursor: str | None, start_part: int) -> Iterator[Part]:
        from ..jobs.tasks import seal_checkpoint

        url, window_left = _resume_state(cursor)
        position: dict[str, int | None] = {}
        stream = self.service.page_stream(self.name, None, len(self.columns), page_size=self.size,
                                          start_url=url, order_by=self.key_columns or None,
                                          window_left=window_left, position=position)
        # each page with what its window may still give (review B2), taken as the page arrives
        pages = ((records, following, position.get("left")) for records, following in stream)
        number = start_part
        # sap R14: an entity with no $count may have no record at all; one empty last part ends
        # its read (the runner needs a part to record the object), never zero parts
        pending: tuple[list[dict[str, Any]], str | None, int | None] | None = \
            next(pages, None) or ([], None, None)
        self.cursor_answered = True  # sap R9: the saved cursor itself was accepted
        while pending is not None:
            records, following, left = pending
            next_page = next(pages, None) if following is not None else None
            last = following is None or next_page is None
            if next_page is not None:
                pending = next_page
            else:
                pending = None
            number += 1
            if len(records) * (len(self.columns) + 1) > MAX_CELLS:
                raise ScanError("sql_table_too_large")
            rows = [tuple(cell(record.get(column)) for column in self.columns)
                    for record in records]
            identities, missing = _record_identities(records, self.key_columns or [],
                                                       self.record_fingerprinter)
            documents, _, extra = rows_result(
                [(column, "TEXT") for column in self.columns], rows,
                self.total if self.total is not None else len(rows), self.total is None,
                "full", {}, mask=self.mask, retention_rules=self.retention_rules,
                now_ms=self.now_ms, record_identities=identities)
            extra["records_without_identity"] = missing
            extra.pop("column_profile", None)
            # sap R9: only a server cursor is kept. A $skip offset counts rows, so a row deleted
            # before it would make a resumed read skip one never read; a read interrupted on
            # $skip pages restarts from page one, as RFC ROWSKIPS reads do.
            if not last and following is not None and not offset_cursor(following) \
                    and self.checkpoint_key is not None and self.checkpoint_context is not None:
                # review B2, R4-B1: with what the cursor's window may still give, so a resumed
                # read tells its entity's end from a filled window; never a row count
                extra["odata_checkpoint"] = seal_checkpoint(
                    self.checkpoint_key, self.checkpoint_context,
                    json.dumps({"url": following, "left": left}))
            yield Part(number, documents, extra, last)

    def _restart(self) -> None:
        """Read the entity from page one in this run (an expired cursor, or a resumed window
        that ended where $skip would be needed): counted as a cursor restart."""
        self.start_part = 0
        self.appended = False
        self.restarted = True
        if self.stats is not None:
            self.stats["cursor_expired_restarts"] = (
                self.stats.get("cursor_expired_restarts", 0) + 1)

    def __iter__(self) -> Iterator[Part]:
        resumed = self.checkpoint is not None
        try:
            yield from self._page_parts(self.checkpoint, self.start_part)
        except WindowEndedOnResume:
            # sap R9 (the user, 2026-12-07: "Restart that entity set"): as an expired cursor,
            # the entity is read again from page one; part 1 retires what the resumed parts held
            self._restart()
            try:
                yield from self._page_parts(None, 0)
            except HttpStatus as retry_exc:
                raise read_error(self.read_prefix, retry_exc) from None
        except HttpStatus as exc:
            if resumed and not self.cursor_answered and exc.status in (400, 404, 410):
                # Provider cursors expire. Rebuild the entity from page one; part 1 causes the
                # shared store to invalidate the prior partial generation before replay.
                # sap R9: only when the saved cursor's own request is refused; a later page's
                # 400/404/410 is that read's failure, never a silent restart.
                self._restart()
                try:
                    yield from self._page_parts(None, 0)
                except HttpStatus as retry_exc:
                    raise read_error(self.read_prefix, retry_exc) from None
            else:
                raise read_error(self.read_prefix, exc) from None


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
