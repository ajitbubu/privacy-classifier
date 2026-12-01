"""HubSpot CRM records through the CRM v3 API (gap T97). Standard library only (no extra).

A private (service) app's access token, from a secret, is sent as a bearer token to the API
host only (api_url, https). Give the app read scopes on the objects to scan and nothing more.

One asset per object type (contacts, companies, deals, tickets, the engagements: notes,
emails, calls, meetings, tasks; custom objects by their fully qualified name, p<portal>_<name>),
read as a table, as connectors/salesforce.py reads an object: its properties are the columns,
its records the rows, through the same rows-to-documents step (column classifier profile,
schema drift, retention by column).

- Listing asks each selected standard object for one record: an object the token has no scope
  for (403) is not listed, and counted. Custom objects come from the schemas API; without that
  scope none are listed. A token that can read none of the selected objects fails the source
  (hubspot_forbidden), never an empty scan.
- Modes: sampled | full | metadata_only (property names only). A sample is the newest records
  by last modified date and then the oldest by created date (the search API; it returns at
  most SEARCH_LIMIT records per query). A full read lists every record's id and reads them in
  batches of PAGE.
- Object and property names go into requests only when they match OBJECT_NAME and
  PROPERTY_NAME; paths stay under /crm/v3/; redirects are never followed (connectors/http.py).
- Needs outbound access to HubSpot: an air-gapped site cannot use it.
- Errors carry fixed codes, never the token, record ids or values.
"""

import fnmatch
import json
import re
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from typing import Any, cast

from ..extract.core import MAX_CELLS
from ..schema import Document, ScanError
from .base import AssetReadError, AssetRef, SourceError, read_secret
from .http import Http, HttpStatus, check_endpoint
from .sql import name_candidates, rows_result

API_URL = "https://api.hubapi.com"
# The objects that usually hold personal data, in listing order.
STANDARD_OBJECTS = ("contacts", "companies", "deals", "tickets",
                    "notes", "emails", "calls", "meetings", "tasks")
# ... and every custom object (fully qualified name p<portal id>_<name>).
DEFAULT_INCLUDE = [*STANDARD_OBJECTS, "p[0-9]*_*"]
OBJECT_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,99}$")
PROPERTY_NAME = re.compile(r"^[A-Za-z0-9_]{1,100}$")
RECORD_ID = re.compile(r"^[0-9]{1,30}$")
PAGE = 100  # records per list, search or batch-read call
SEARCH_LIMIT = 10_000  # the search API pages through at most this many results per query
MODIFIED = ("hs_lastmodifieddate", "lastmodifieddate")  # companies, deals... / contacts
CREATED = ("createdate", "hs_createdate")


class HubSpotConnector:
    kind = "hubspot"
    resample = True  # records change in place: never skipped as unchanged (gap O1)

    def __init__(self, *, access_token_secret: str, include: list[str] | None = None,
                 exclude: list[str] | None = None, mode: str = "sampled",
                 sample_rows: int = 1000, api_url: str = API_URL,
                 mask: Callable[[str], str] = lambda name: name,
                 sleep: Callable[[float], None] | None = None):
        self.api_url = check_endpoint(api_url, "hubspot_endpoint_not_https")
        self.access_token_secret = access_token_secret
        self.include = include if include is not None else list(DEFAULT_INCLUDE)
        self.exclude = exclude or []
        self.mode, self.sample_rows = mode, sample_rows
        self.mask = mask
        self.retention_rules: list[Any] = []  # set by the runner (gap O3)
        self.now_ms = 0
        self.stats = {"objects": 0, "objects_not_permitted": 0, "custom_objects_unavailable": 0,
                      "throttled_retries": 0}
        self._http = Http(self.stats, sleep)
        self._token: str | None = None

    # --- HTTP -------------------------------------------------------------------------
    def _call(self, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        """GET (or, with a body, POST) a CRM v3 path as JSON."""
        if not path.startswith("/crm/v3/"):
            raise HttpStatus(1)  # never reached with names checked; the token stays on the CRM API
        if self._token is None:
            self._token = read_secret(self.access_token_secret, "hubspot_secret_unreadable")
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.api_url + path, data=data, headers=headers,
                                         method="POST" if body is not None else "GET")
        try:
            return cast(dict[str, Any], json.loads(self._http.send(request)))
        except ValueError:
            raise HttpStatus(1) from None  # not JSON (or cut at the size cap)

    # --- listing ----------------------------------------------------------------------
    def _selected(self, name: str) -> bool:
        def matches(patterns: list[str]) -> bool:  # object names ignore case
            return any(fnmatch.fnmatch(name.lower(), p.lower()) for p in patterns)

        return matches(self.include) and not matches(self.exclude)

    def list_assets(self) -> Iterator[AssetRef]:
        names: list[str] = []
        refused = 0
        for name in STANDARD_OBJECTS:
            if not self._selected(name):
                continue
            try:
                self._call(f"/crm/v3/objects/{name}?limit=1&archived=false")
            except HttpStatus as exc:
                if exc.status not in (403, 404):
                    raise SourceError(_source_code(exc)) from None
                refused += 1  # no scope for it (or not in this account): not listed
                continue
            names.append(name)
        try:
            schemas = self._call("/crm/v3/schemas")
            custom = sorted(str(item.get("fullyQualifiedName") or "")
                            for item in schemas.get("results") or [])
        except HttpStatus as exc:
            if exc.status != 403:
                raise SourceError(_source_code(exc)) from None
            custom = []  # no schemas scope: custom objects are not listed
            self.stats["custom_objects_unavailable"] = 1
        names += [name for name in custom if OBJECT_NAME.match(name) and self._selected(name)
                  and name not in names]
        self.stats["objects_not_permitted"] = refused
        if not names and refused:
            raise SourceError("hubspot_forbidden")  # no read scope for any selected object
        for name in names:
            self.stats["objects"] += 1
            yield AssetRef(locator=name, filename=f"{name}.sqltable",
                           digest=f"hubspot:{self.mode}", metadata={"kind": "table"})

    def refs_for(self, locators: list[str]) -> list[AssetRef]:  # no change watch for records
        raise SourceError("watch_not_supported")

    # --- reading ----------------------------------------------------------------------
    def _object(self, ref: AssetRef) -> str:
        if not OBJECT_NAME.match(ref.locator):
            raise AssetReadError("sql_table_unreadable")
        return ref.locator

    def _properties(self, name: str) -> list[tuple[str, str]]:
        """(name, type) of each property the object has, in the API's order."""
        try:
            described = self._call(f"/crm/v3/properties/{name}?archived=false")
        except HttpStatus as exc:
            raise _read_error(exc, "sql_table_unreadable") from None
        properties = [(str(p.get("name", "")), str(p.get("type", "")).lower())
                      for p in described.get("results") or [] if not p.get("archived")]
        properties = [(p, kind) for p, kind in properties if PROPERTY_NAME.match(p)]
        if not properties:
            raise AssetReadError("sql_table_unreadable")
        return properties

    def probe(self, ref: AssetRef) -> None:
        """Read the properties and one record (for `sources test`)."""
        name = self._object(ref)
        self._properties(name)
        try:
            self._call(f"/crm/v3/objects/{name}?limit=1&archived=false")
        except HttpStatus as exc:
            raise _read_error(exc) from None

    def read(self, ref: AssetRef) -> bytes:
        raise AssetReadError("sql_tables_are_read_as_rows")

    def scan(self, ref: AssetRef) -> tuple[list[Document], str, dict[str, Any]]:
        """(documents, coverage, extra metadata) for one object, as SqlConnector.scan."""
        name = self._object(ref)
        properties = self._properties(name)
        extra: dict[str, Any] = {
            "columns": len(properties),
            "column_names": sorted(self.mask(p) for p, _ in properties)}

        if self.mode == "metadata_only":
            candidates = [{"column": self.mask(p), "entity": entity}
                          for p, _ in properties for entity in name_candidates(p)]
            return [], "metadata_only", {**extra, "name_based_candidates": candidates}

        columns = [p for p, _ in properties]
        try:
            total = int(self._call(f"/crm/v3/objects/{name}/search", {
                "filterGroups": [], "properties": ["hs_object_id"], "limit": 1}).get("total") or 0)
            to_read = total if self.mode == "full" else min(total, self.sample_rows)
            if to_read * len(columns) > MAX_CELLS:
                # Refuse before reading: the rows would be held in memory.
                raise ScanError("sql_table_too_large")
            rows = self._rows(name, columns, total)
        except HttpStatus as exc:
            raise _read_error(exc) from None
        return rows_result([(p, kind.upper()) for p, kind in properties], rows, total, False,
                           "full", extra, mask=self.mask, retention_rules=self.retention_rules,
                           now_ms=self.now_ms)

    def _rows(self, name: str, columns: list[str], total: int) -> list[tuple[Any, ...]]:
        """Every record, or the newest by last modified date and the oldest by created date
        (the oldest are what retention rules look for), each record once."""
        if self.mode == "full" or total <= self.sample_rows:
            records = self._every_record(name, columns)
        else:
            limit = int(self.sample_rows)
            available = set(columns)
            orders: list[tuple[str, str]] = []
            for fields, direction in ((MODIFIED, "DESCENDING"), (CREATED, "ASCENDING")):
                field = next((f for f in fields if f in available), None)
                if field:
                    orders.append((field, direction))
            orders = orders or [("hs_object_id", "ASCENDING")]
            picked: dict[str, dict[str, Any]] = {}
            for index, (field, direction) in enumerate(orders):
                want = limit // 2 if index == 0 and len(orders) > 1 else limit
                for record in self._search(name, columns, field, direction, min(want, SEARCH_LIMIT)):
                    if len(picked) >= limit:
                        break
                    picked.setdefault(str(record.get("id")), record)
            records = list(picked.values())
        return [tuple((record.get("properties") or {}).get(c) for c in columns) for record in records]

    def _search(self, name: str, columns: list[str], field: str, direction: str,
                want: int) -> list[dict[str, Any]]:
        """Up to want records of one object, sorted by one property, following the pages."""
        records: list[dict[str, Any]] = []
        after: str | None = None
        while len(records) < want:
            body: dict[str, Any] = {"filterGroups": [], "properties": columns,
                                    "sorts": [{"propertyName": field, "direction": direction}],
                                    "limit": min(PAGE, want - len(records))}
            if after is not None:
                body["after"] = after
            page = self._call(f"/crm/v3/objects/{name}/search", body)
            records.extend(page.get("results") or [])
            after = _next(page)
            if after is None:
                break
        return records[:want]

    def _every_record(self, name: str, columns: list[str]) -> list[dict[str, Any]]:
        """Every record: the ids a page at a time, then their properties in one batch read."""
        records: list[dict[str, Any]] = []
        after: str | None = None
        while True:
            query = {"limit": str(PAGE), "archived": "false", **({"after": after} if after else {})}
            page = self._call(f"/crm/v3/objects/{name}?{urllib.parse.urlencode(query)}")
            ids = [str(r.get("id")) for r in page.get("results") or []
                   if RECORD_ID.match(str(r.get("id")))]
            if ids:
                read = self._call(f"/crm/v3/objects/{name}/batch/read", {
                    "properties": columns, "inputs": [{"id": i} for i in ids]})
                by_id = {str(r.get("id")): r for r in read.get("results") or []}
                records.extend(by_id[i] for i in ids if i in by_id)
            after = _next(page)
            if after is None:
                return records


def _next(page: dict[str, Any]) -> str | None:
    """The cursor of the next page, if any."""
    after = ((page.get("paging") or {}).get("next") or {}).get("after")
    return str(after) if after not in (None, "") else None


def _source_code(exc: HttpStatus) -> str:
    return {0: "hubspot_unreachable", 401: "hubspot_auth_failed",
            403: "hubspot_forbidden"}.get(exc.status, "hubspot_list_failed")


def _read_error(exc: HttpStatus, other: str = "sql_read_failed") -> Exception:
    if exc.status in (0, 401):
        return SourceError(_source_code(exc))
    return AssetReadError({403: "permission_denied", 404: "asset_vanished",
                           429: "throttled", 503: "throttled"}.get(exc.status, other))
