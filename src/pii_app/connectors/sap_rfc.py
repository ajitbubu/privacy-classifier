"""SAP ECC / S/4 ABAP tables through RFC_READ_TABLE, called over https at SAP's SOAP-RFC service
(gap T105). Standard library and defusedxml only: no SAP SDK or driver.

- POST <base_url>/sap/bc/soap/rfc?sap-client=<NNN>, SOAP 1.1, Basic auth with an RFC user. The
  credentials go to base_url only (https; 127.0.0.1 for tests) and redirects are never followed
  (connectors/http.py).
- One asset per table named in `tables`. Field definitions come from DDIF_FIELDINFO_GET: the
  key fields, lengths and types. Raw (binary) fields are skipped and counted, as SQL skips
  binary columns; strings and fields too wide to read beside the key are skipped and counted.
- RFC_READ_TABLE returns rows of at most ROW_WIDTH characters, so the fields are read in
  chunks that fit, with no delimiter (a value may hold any character): each field is sliced
  out of the row by the OFFSET and LENGTH the call returns. Every chunk carries the key fields,
  and chunks are joined by the key's values, never by position. A row whose key is missing from
  a chunk, or appears twice in one (rows changing between calls), is dropped and counted.
- Modes: sampled (the first sample_rows rows, ROWCOUNT; one more is asked for to tell whether
  more exist: no count is cheap, so coverage is sampled:N/N+), full (ROWSKIPS pages; past the
  extraction limit the table is refused, never cut short) and metadata_only (field names and
  name-based candidates from the field names and their dictionary texts, no row read).
- Answers are parsed with defusedxml with DTDs forbidden; one over MAX_BYTES is refused.
- SOAP faults map to fixed codes by the RFC exception's name. Fault text is never echoed into
  errors or logs; neither is a value, a key or the password.
"""

import base64
import re
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any
from xml.etree.ElementTree import Element  # the type only: parsing is defusedxml's
from xml.sax.saxutils import escape

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from ..extract.core import MAX_BYTES, MAX_CELLS
from ..schema import Document, RecordIdentity, ScanError
from .base import AssetReadError, AssetRef, Part, Parts, SourceError, read_secret
from .http import Http, HttpStatus, _NoRedirect, check_endpoint
from .sap_contract import SAP_RFC
from .sql import name_candidates, rows_result

# The tables that usually hold personal data: customers, vendors, addresses (with e-mail and
# phone), business partners, and HR master data (personal data, addresses, bank details, and
# communication).
# HR tables are deliberately excluded: adding one requires an explicit administrator scope choice
# and the SAP-side HR authorization policy.
DEFAULT_TABLES = ["KNA1", "LFA1", "ADRC", "ADR6", "ADR2", "BUT000"]
TABLE_NAME = re.compile(r"^[A-Z0-9_/]{1,30}$")
FIELD_NAME = re.compile(r"^[A-Z0-9_/]{1,30}$")
CLIENT = re.compile(r"^[0-9]{3}$")
ROW_WIDTH = 512  # RFC_READ_TABLE's row (TAB512)
PAGE_ROWS = 2000  # rows per call: about 1 MB of XML, far below MAX_BYTES
PATH = "/sap/bc/soap/rfc"
RFC_NS = "urn:sap-com:document:sap:rfc:functions"
BINARY_DATATYPES = {"RAW", "RSTR", "LRAW", "GEOM"}
BINARY_INTTYPES = {"X", "y"}
STRING_DATATYPES = {"STRG", "SSTR"}
STRING_INTTYPES = {"g"}
# RFC exception names (RFC_READ_TABLE, DDIF_FIELDINFO_GET) -> the asset's code.
FAULT_CODES = {
    "NOT_FOUND": "sap_rfc_table_not_found",
    "TABLE_NOT_AVAILABLE": "sap_rfc_table_not_found",
    "TABLE_WITHOUT_DATA": "sap_rfc_not_a_table",
    "NOT_AUTHORIZED": "sap_rfc_table_not_authorized",
    "DATA_BUFFER_EXCEEDED": "sap_rfc_row_too_wide",
    "FIELD_NOT_VALID": "sap_rfc_field_not_valid",
}
# A fault for the RFC user's missing S_RFC: SAP gives it no exception name, only its text,
# which is looked at to classify it, never kept.
RFC_AUTHORITY = re.compile(r"\bno\s+rfc\s+authori[sz]ation\b|\bS_RFC\b", re.IGNORECASE)


@dataclass(frozen=True)
class _Field:
    name: str
    key: bool
    width: int  # characters it takes in RFC_READ_TABLE's row (a budget: at least its length)
    datatype: str
    inttype: str
    text: str  # the dictionary's short text (metadata, for name-based candidates)

    @property
    def binary(self) -> bool:
        return self.datatype in BINARY_DATATYPES or self.inttype in BINARY_INTTYPES

    @property
    def string(self) -> bool:
        return self.datatype in STRING_DATATYPES or self.inttype in STRING_INTTYPES


class _Fault(Exception):
    """A SOAP fault: the RFC exception's name (upper case, or ""), and whether it is the RFC
    user's missing authority for the function module. Never its text."""

    def __init__(self, name: str, rfc_authority: bool):
        self.name, self.rfc_authority = name, rfc_authority
        super().__init__(name)


class _FaultsPass(urllib.request.HTTPErrorProcessor):
    """SOAP faults come with status 500: their body is read as the answer, not an error."""

    def http_response(self, request: Any, response: Any) -> Any:
        if response.code == 500:
            return response
        return super().http_response(request, response)

    https_response = http_response


def _local(tag: Any) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _child(element: Element, name: str) -> Element | None:
    return next((c for c in element if _local(c.tag) == name), None)


def _text(element: Element, name: str) -> str:
    child = _child(element, name)
    return (child.text or "") if child is not None else ""


def _items(element: Element, name: str) -> list[Element]:
    table = _child(element, name)
    return [] if table is None else [c for c in table if _local(c.tag) == "item"]


def envelope(function: str, params: dict[str, str], tables: dict[str, list[dict[str, str]]]) -> bytes:
    """A SOAP 1.1 request calling one function module; every value XML-escaped. A table
    parameter is sent even when empty: the SOAP-RFC service returns only those sent."""
    parts = [f"<{name}>{escape(value)}</{name}>" for name, value in params.items()]
    for name, rows in tables.items():
        items = "".join("<item>" + "".join(f"<{k}>{escape(v)}</{k}>" for k, v in row.items())
                        + "</item>" for row in rows)
        parts.append(f"<{name}>{items}</{name}>")
    return ('<?xml version="1.0" encoding="utf-8"?>'
            '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/">'
            f'<soapenv:Body><urn:{function} xmlns:urn="{RFC_NS}">{"".join(parts)}'
            f'</urn:{function}></soapenv:Body></soapenv:Envelope>').encode("utf-8")


def parse_answer(data: bytes, function: str) -> Element:
    """The function's response element, or _Fault; AssetReadError(sap_rfc_bad_response) for
    anything else, a DTD or an entity included."""
    try:
        root = ElementTree.fromstring(data, forbid_dtd=True)
    except (DefusedXmlException, ElementTree.ParseError, ValueError):
        raise AssetReadError("sap_rfc_bad_response") from None
    body = _child(root, "Body") if _local(root.tag) == "Envelope" else None
    answer = next(iter(body), None) if body is not None else None
    if answer is None:
        raise AssetReadError("sap_rfc_bad_response")
    if _local(answer.tag) == "Fault":
        detail = _child(answer, "detail")
        name = ""
        if detail is not None:
            found = next((e for e in detail.iter() if _local(e.tag) == "Name"), None)
            name = (found.text or "").strip().upper() if found is not None else ""
        words = " ".join(t for t in answer.itertext())
        raise _Fault(name, bool(RFC_AUTHORITY.search(words)))
    if _local(answer.tag) != f"{function}.Response":
        raise AssetReadError("sap_rfc_bad_response")
    return answer


class SapRfcConnector:
    kind = "sap_rfc"
    sap_capabilities = SAP_RFC
    resample = True  # rows change in place: never skipped as unchanged (gap O1)

    def __init__(self, *, base_url: str, sap_client: str, user: str, password_secret: str,
                 tables: list[str] | None = None, mode: str = "sampled", sample_rows: int = 1000,
                 max_rows: int = 100_000,
                 hr_approved: bool = False,
                 mask: Callable[[str], str] = lambda name: name,
                 sleep: Callable[[float], None] | None = None):
        self.base_url = check_base_url(base_url)
        if not CLIENT.match(sap_client):
            raise SourceError("sap_rfc_client_invalid")
        tables = list(DEFAULT_TABLES) if tables is None else tables
        if not tables or not all(TABLE_NAME.match(t) for t in tables):
            raise SourceError("sap_rfc_table_name_invalid")
        if any(table.startswith("PA") for table in tables) and not hr_approved:
            raise SourceError("sap_rfc_hr_approval_required")
        if not 1 <= max_rows <= 10_000_000:
            raise SourceError("sap_rfc_row_limit_invalid")
        self.sap_client, self.user, self.password_secret = sap_client, user, password_secret
        self.tables = list(dict.fromkeys(tables))
        self.hr_approved = hr_approved
        self.mode, self.sample_rows, self.max_rows = mode, sample_rows, max_rows
        self.mask = mask
        self.retention_rules: list[Any] = []  # set by the runner (gap O3)
        self.now_ms = 0
        self.stats = {"tables": 0, "binary_columns_skipped": 0, "fields_skipped": 0,
                      "rows_dropped": 0, "throttled_retries": 0}
        self._http = Http(self.stats, sleep)
        self._http._opener = urllib.request.build_opener(_NoRedirect, _FaultsPass)
        self._auth: str | None = None

    # --- SOAP ---------------------------------------------------------------------------
    def _call(self, function: str, params: dict[str, str],
              tables: dict[str, list[dict[str, str]]]) -> Element:
        """Call one function module. Raises HttpStatus, _Fault or AssetReadError."""
        if self._auth is None:
            password = read_secret(self.password_secret, "sap_rfc_secret_unreadable")
            self._auth = "Basic " + base64.b64encode(f"{self.user}:{password}".encode()).decode()
        url = f"{self.base_url}{PATH}?{urllib.parse.urlencode({'sap-client': self.sap_client})}"
        request = urllib.request.Request(url, data=envelope(function, params, tables), method="POST",
                                         headers={"Authorization": self._auth,
                                                  "Content-Type": "text/xml; charset=utf-8",
                                                  "SOAPAction": f"{RFC_NS}:{function}"})
        data = self._http.send(request)
        if len(data) > MAX_BYTES:
            raise AssetReadError("sap_rfc_response_too_large")
        return parse_answer(data, function)

    # --- listing ------------------------------------------------------------------------
    def list_assets(self) -> Iterator[AssetRef]:
        """The tables named. One call first, so a wrong password, an unreachable system or a
        user without RFC authority fails the source here, not table by table."""
        try:
            self._call("DDIF_FIELDINFO_GET", {"TABNAME": self.tables[0], "ALL_TYPES": "X"},
                       {"DFIES_TAB": []})
        except _Fault as exc:
            if exc.rfc_authority:
                raise SourceError("sap_rfc_function_not_authorized") from None
            # the table's own fault (not found...): the service answered, the user signed in
        except HttpStatus as exc:
            raise SourceError(_source_code(exc.status)) from None
        except AssetReadError as exc:
            raise SourceError(exc.code) from None
        for name in self.tables:
            self.stats["tables"] += 1
            yield AssetRef(locator=name, filename=f"{name}.sqltable", digest=f"sap_rfc:{self.mode}",
                           metadata={"kind": "table"})

    def refs_for(self, locators: list[str]) -> list[AssetRef]:  # no change watch for tables
        raise SourceError("watch_not_supported")

    # --- reading ------------------------------------------------------------------------
    def _table(self, ref: AssetRef) -> str:
        if not TABLE_NAME.match(ref.locator):
            raise AssetReadError("sql_table_unreadable")
        return ref.locator

    def _fields(self, table: str) -> list[_Field]:
        answer = self._call("DDIF_FIELDINFO_GET", {"TABNAME": table, "ALL_TYPES": "X"},
                            {"DFIES_TAB": []})
        fields = []
        try:
            for item in _items(answer, "DFIES_TAB"):
                name = _text(item, "FIELDNAME").strip()
                if not FIELD_NAME.match(name):
                    continue  # .INCLUDE and other non-fields
                inttype = _text(item, "INTTYPE").strip()
                width = max(int(_text(item, "LENG") or 0), int(_text(item, "OUTPUTLEN") or 0))
                if inttype == "P":
                    width += 2  # sign and decimal separator
                fields.append(_Field(name, _text(item, "KEYFLAG").strip() == "X", width,
                                     _text(item, "DATATYPE").strip().upper(), inttype,
                                     _text(item, "FIELDTEXT").strip()))
        except ValueError:
            raise AssetReadError("sap_rfc_bad_response") from None
        if not fields:
            raise AssetReadError("sap_rfc_table_not_found")
        return fields

    def probe(self, ref: AssetRef) -> None:
        """Read the field definitions and one row (for `sources test`)."""
        table = self._table(ref)
        try:
            fields = self._fields(table)
            keys, chunks, _ = _plan(fields)
            self._read_chunk(table, keys or chunks[0][:1], 1, 1)
        except (HttpStatus, _Fault) as exc:
            raise _read_error(exc) from None

    def read(self, ref: AssetRef) -> bytes:
        raise AssetReadError("sql_tables_are_read_as_rows")

    def scan_parts(self, ref: AssetRef, record_fingerprinter: Any = None) -> "RfcParts":
        """Stream a full table in bounded ROWSKIPS pages for the runner.

        RFC_READ_TABLE has no stable continuation key, so these parts are deliberately not
        resumable. An interrupted read restarts from row zero on the next run.
        """
        table = self._table(ref)
        try:
            fields = self._fields(table)
            keys, chunks, wide = _plan(fields)
        except (HttpStatus, _Fault) as exc:
            raise _read_error(exc) from None
        binary = [field for field in fields if field.binary]
        self.stats["binary_columns_skipped"] += len(binary)
        self.stats["fields_skipped"] += len(wide)
        readable = list(dict.fromkeys([*keys, *(field for chunk in chunks for field in chunk)]))
        whole = "partial:fields_skipped" if wide else (
            "partial:binary_columns_skipped" if binary else "full")
        extra: dict[str, Any] = {
            "columns": len(fields),
            "column_names": sorted(self.mask(field.name) for field in fields),
            "binary_columns_skipped": sorted(self.mask(field.name) for field in binary),
            "fields_skipped": sorted(self.mask(field.name) for field in wide),
            "record_identity_available": bool(keys and record_fingerprinter),
        }
        return RfcParts(self, table, readable, keys, chunks, whole, extra,
                        record_fingerprinter=record_fingerprinter)

    def scan(self, ref: AssetRef, record_fingerprinter: Any = None
             ) -> tuple[list[Document], str, dict[str, Any]]:
        """(documents, coverage, extra metadata) for one table, as SqlConnector.scan."""
        table = self._table(ref)
        try:
            fields = self._fields(table)
            binary = [f for f in fields if f.binary]
            extra: dict[str, Any] = {
                "columns": len(fields),
                "column_names": sorted(self.mask(f.name) for f in fields),
                "binary_columns_skipped": sorted(self.mask(f.name) for f in binary)}
            if self.mode == "metadata_only":
                candidates = [{"column": self.mask(f.name), "entity": entity} for f in fields
                              for entity in dict.fromkeys(name_candidates(f.name)
                                                          + name_candidates(f.text))]
                return [], "metadata_only", {**extra, "name_based_candidates": candidates}
            keys, chunks, wide = _plan(fields)
            extra["record_identity_available"] = bool(keys and record_fingerprinter)
            self.stats["binary_columns_skipped"] += len(binary)
            self.stats["fields_skipped"] += len(wide)
            extra["fields_skipped"] = sorted(self.mask(f.name) for f in wide)
            readable = [f for f in fields if f in keys or any(f in c for c in chunks)]
            limit = self.max_rows if self.mode == "full" else self.sample_rows + 1
            parts = [self._read_chunk(table, [*keys, *chunk], limit, len(readable))
                     for chunk in chunks]
        except (HttpStatus, _Fault) as exc:
            raise _read_error(exc) from None
        rows, dropped = _join(parts, [f.name for f in keys])
        more = limit is not None and len(parts[0]) >= limit
        rows = rows[:self.sample_rows] if more else rows
        self.stats["rows_dropped"] += dropped
        extra["rows_dropped"] = dropped
        whole = ("partial:rows_changed_during_read" if dropped
                 else "partial:fields_skipped" if wide
                 else "partial:binary_columns_skipped" if binary else "full")
        identities, missing = _record_identities(rows, keys, record_fingerprinter)
        extra["records_without_identity"] = missing
        documents, coverage, meta = rows_result(
            [(f.name, f.datatype) for f in readable],
            [tuple(row.get(f.name) for f in readable) for row in rows], len(rows), False, whole,
            extra, mask=self.mask, retention_rules=self.retention_rules, now_ms=self.now_ms,
            record_identities=identities)
        if more:  # no cheap count: more rows may exist
            coverage = ("partial:rfc_row_cap_reached" if self.mode == "full"
                        else f"sampled:{len(rows)}/{len(rows)}+")
            meta["rows_total"] = None
        if self.mode == "full":
            meta["row_limit"] = self.max_rows
            meta["row_limit_reached"] = more
        return documents, coverage, meta

    def _read_chunk(self, table: str, fields: list[_Field], limit: int | None,
                    columns: int) -> list[dict[str, str | None]]:
        """Up to limit rows (every row with none) of some fields, by ROWSKIPS pages; each value
        sliced from the row by the OFFSET and LENGTH the call returns, trailing spaces trimmed
        (an empty value is None: ABAP has no NULL). columns: the table's readable fields, for
        the extraction limit."""
        rows: list[dict[str, str | None]] = []
        wanted = {f.name for f in fields}
        while True:
            count = PAGE_ROWS if limit is None else min(PAGE_ROWS, limit - len(rows))
            answer = self._call("RFC_READ_TABLE", {
                "QUERY_TABLE": table, "ROWSKIPS": str(len(rows)), "ROWCOUNT": str(count)},
                {"OPTIONS": [], "FIELDS": [{"FIELDNAME": f.name} for f in fields], "DATA": []})
            try:
                layout = [(_text(i, "FIELDNAME").strip(), int(_text(i, "OFFSET") or 0),
                           int(_text(i, "LENGTH") or 0)) for i in _items(answer, "FIELDS")]
            except ValueError:
                raise AssetReadError("sap_rfc_bad_response") from None
            if {name for name, _, _ in layout} != wanted or len(layout) != len(wanted) or any(
                    offset < 0 or length < 0 or offset + length > ROW_WIDTH
                    for _, offset, length in layout):
                raise AssetReadError("sap_rfc_bad_response")
            page = [_text(item, "WA") for item in _items(answer, "DATA")]
            if len(page) > count:
                raise AssetReadError("sap_rfc_bad_response")
            for line in page:
                rows.append({name: line[offset:offset + length].rstrip() or None
                             for name, offset, length in layout})
            if len(rows) * columns > MAX_CELLS:
                # refused, never cut short: the rows are held in memory
                raise ScanError("sql_table_too_large")
            if len(page) < count or (limit is not None and len(rows) >= limit):
                return rows

    def _read_chunk_page(self, table: str, fields: list[_Field], offset: int,
                         count: int, columns: int
                         ) -> tuple[list[dict[str, str | None]], bool]:
        """Read one bounded RFC page and return whether the provider filled it completely."""
        answer = self._call("RFC_READ_TABLE", {
            "QUERY_TABLE": table, "ROWSKIPS": str(offset), "ROWCOUNT": str(count)},
            {"OPTIONS": [], "FIELDS": [{"FIELDNAME": f.name} for f in fields], "DATA": []})
        wanted = {field.name for field in fields}
        try:
            layout = [(_text(item, "FIELDNAME").strip(), int(_text(item, "OFFSET") or 0),
                       int(_text(item, "LENGTH") or 0)) for item in _items(answer, "FIELDS")]
        except ValueError:
            raise AssetReadError("sap_rfc_bad_response") from None
        if {name for name, _, _ in layout} != wanted or len(layout) != len(wanted) or any(
                offset < 0 or length < 0 or offset + length > ROW_WIDTH
                for _, offset, length in layout):
            raise AssetReadError("sap_rfc_bad_response")
        lines = [_text(item, "WA") for item in _items(answer, "DATA")]
        if len(lines) > count:
            raise AssetReadError("sap_rfc_bad_response")
        rows = [{name: line[offset:offset + length].rstrip() or None
                 for name, offset, length in layout} for line in lines]
        if len(rows) * columns > MAX_CELLS:
            raise ScanError("sql_table_too_large")
        return rows, len(lines) == count


@dataclass
class RfcParts(Parts):
    """A full RFC table as bounded, sequential pages. ROWSKIPS is not a durable cursor."""
    connector: SapRfcConnector
    table: str
    readable: list[_Field]
    keys: list[_Field]
    chunks: list[list[_Field]]
    whole: str
    extra: dict[str, Any]
    record_fingerprinter: Any = None
    total_rows: int = 0
    dropped_rows: int = 0
    page_count: int = 0
    finished: bool = False
    row_cap_reached: bool = False
    cell_cap_reached: bool = False
    # page 0 as table_sample read it: (count, chunks' rows, full), taken by __iter__
    _first: tuple[int, list[list[dict[str, str | None]]], bool] | None = None
    counted = ("rows_read", "null_cells", "rows_dropped", "read_pages",
               "records_without_identity")

    @property
    def page_size(self) -> int:
        # Include the table header row in the same cell budget used by table_segments().
        if len(self.readable) + 1 > MAX_CELLS:
            raise ScanError("sql_table_too_large")
        return max(1, min(PAGE_ROWS, MAX_CELLS // (len(self.readable) + 1)))

    @property
    def expected(self) -> int:
        # The source offers no cheap count; this is only a lower-bound estimate.
        return 1

    @property
    def complete(self) -> bool:
        # sap R14: a read ended by max_rows or the cell limit is not the whole table
        return not (self.row_cap_reached or self.cell_cap_reached)

    def coverage(self) -> str:
        if self.row_cap_reached:
            return "partial:rfc_row_cap_reached"
        if self.cell_cap_reached:
            return "partial:rfc_cell_cap_reached"
        if self.dropped_rows:
            return "partial:rows_changed_during_read"
        if self.page_count > 1:
            if self.whole.startswith("partial:"):
                return "partial:rfc_rowskips_no_snapshot_and_skipped_columns"
            return "partial:rfc_rowskips_no_snapshot"
        return self.whole

    def metadata(self) -> dict[str, Any]:
        result = {**self.extra, "rows_dropped": self.dropped_rows,
                  "read_pages": self.page_count, "consistency": "best_effort",
                  "row_limit": self.connector.max_rows,
                  "row_limit_reached": self.row_cap_reached,
                  "cell_limit_reached": self.cell_cap_reached}
        if self.finished and not (self.row_cap_reached or self.cell_cap_reached):
            result.update(rows_total=self.total_rows, rows_total_estimated=False)
        else:
            result.update(rows_total=None, rows_total_estimated=False)
        return result

    def table_sample(self) -> tuple[list[Document], dict[str, Any]]:
        # sap R6: the sample is the read's own first page, kept for __iter__ so page 0 is asked
        # for once.
        self._first = (self._limit(), *self._fetch(0, self._limit()))
        documents, extra, _ = self._build(self._first[1], self._first[2], update_totals=False)
        return documents, extra

    def _limit(self) -> int:
        """Rows for page 0: a page, or fewer when the table's row limit is smaller."""
        return min(self.page_size, self.connector.max_rows, self._cell_rows())

    def _cell_rows(self) -> int:
        """sap R14: the rows the extraction cell limit allows for the whole table."""
        return MAX_CELLS // max(1, len(self.readable))

    def _fetch(self, offset: int, count: int) -> tuple[list[list[dict[str, str | None]]], bool]:
        page_rows: list[list[dict[str, str | None]]] = []
        full = False
        try:
            for chunk in self.chunks:
                selected = list(dict.fromkeys([*self.keys, *chunk]))
                rows, more = self.connector._read_chunk_page(
                    self.table, selected, offset, count, len(self.readable))
                page_rows.append(rows)
                full = full or more
        except (HttpStatus, _Fault) as exc:
            raise _read_error(exc) from None
        return page_rows, full

    def _read_page(self, offset: int, count: int) -> tuple[list[Document], dict[str, Any], bool]:
        first, self._first = self._first, None
        if offset == 0 and first is not None and first[0] == count:
            return self._build(first[1], first[2])
        return self._build(*self._fetch(offset, count))

    def _build(self, page_rows: list[list[dict[str, str | None]]], full: bool, *,
               update_totals: bool = True) -> tuple[list[Document], dict[str, Any], bool]:
        rows, dropped = _join(page_rows, [field.name for field in self.keys])
        columns = [(field.name, field.datatype) for field in self.readable]
        identities, missing = _record_identities(rows, self.keys, self.record_fingerprinter)
        documents, _, extra = rows_result(
            columns, [tuple(row.get(field.name) for field in self.readable) for row in rows],
            len(rows), False, self.whole, {}, mask=self.connector.mask,
            retention_rules=self.connector.retention_rules, now_ms=self.connector.now_ms,
            record_identities=identities)
        extra["rows_dropped"] = dropped
        extra["records_without_identity"] = missing
        if update_totals:
            self.dropped_rows += dropped
            self.total_rows += len(rows)
            extra.pop("column_profile", None)
            extra.pop("rows_total", None)
            extra.pop("rows_total_estimated", None)
        return documents, extra, full

    def __iter__(self) -> Iterator[Part]:
        # sap R14 (user decision 2026-12-07): the cell limit ends the read like max_rows does:
        # the parts read are kept and the table ends partial:rfc_cell_cap_reached, never
        # sql_table_too_large after parts were committed.
        cap = min(self.connector.max_rows, self._cell_rows())
        offset = number = 0
        while True:
            number += 1
            remaining = cap - self.total_rows
            if remaining <= 0:
                return
            count = min(self.page_size, remaining)
            documents, extra, full = self._read_page(offset, count)
            reached = self.total_rows >= cap and full
            self.row_cap_reached = reached and self.total_rows >= self.connector.max_rows
            self.cell_cap_reached = reached and not self.row_cap_reached
            final = not full or reached
            self.finished = final
            self.page_count += 1
            extra["read_pages"] = 1
            self.connector.stats["rows_dropped"] += int(extra["rows_dropped"])
            yield Part(number, documents, extra, final)
            if final:
                return
            offset += count


def check_base_url(url: str) -> str:
    """The system's https ICM address (scheme, host and port only), without a trailing slash."""
    url = check_endpoint(url, "sap_rfc_endpoint_not_https")
    parts = urllib.parse.urlsplit(url)
    if (not parts.hostname or parts.username or parts.password or parts.path not in ("", "/")
            or parts.query or parts.fragment):
        raise SourceError("sap_rfc_endpoint_invalid")
    return url


def _plan(fields: list[_Field]) -> tuple[list[_Field], list[list[_Field]], list[_Field]]:
    """(key fields, chunks of the other fields, fields skipped as unreadable): each chunk with
    the key fits in ROW_WIDTH. Raw fields are left out (the caller counts them); strings and
    fields wider than the room beside the key are skipped."""
    usable = [f for f in fields if not f.binary]
    keys = [f for f in usable if f.key and not f.string]
    room = ROW_WIDTH - sum(f.width for f in keys)
    if room < 0:
        raise AssetReadError("sap_rfc_key_too_wide")
    skipped = [f for f in usable if f.string or (not f.key and f.width > room)]
    chunks: list[list[_Field]] = []
    used = room
    for f in usable:
        if f.key or f in skipped:
            continue
        if used + f.width > room:
            chunks.append([])
            used = 0
        chunks[-1].append(f)
        used += f.width
    chunks = chunks or [[]]
    if not keys and len(chunks) > 1:
        raise AssetReadError("sap_rfc_no_key")  # chunks could not be joined
    if not keys and not chunks[0]:
        raise AssetReadError("sap_rfc_no_readable_field")
    return keys, chunks, skipped


def _record_identities(rows: list[dict[str, str | None]], keys: list[_Field],
                       fingerprinter: Any) -> tuple[list[RecordIdentity | None], int]:
    if not keys or fingerprinter is None:
        return [None] * len(rows), len(rows)
    identities: list[RecordIdentity | None] = []
    for row in rows:
        values = [(key.name, row.get(key.name)) for key in keys]
        identities.append(fingerprinter(values) if all(value is not None for _, value in values)
                          else None)
    return identities, sum(identity is None for identity in identities)


def _join(parts: list[list[dict[str, str | None]]],
          keys: list[str]) -> tuple[list[dict[str, str | None]], int]:
    """The chunks' rows joined by the key's values, in the first chunk's order, and how many
    keys were dropped: missing from a chunk, or seen twice in one (rows changing between calls).
    Never joined by position."""
    if len(parts) == 1:
        return parts[0], 0
    indexes, ambiguous = [], set()
    for part in parts:
        index: dict[tuple[str | None, ...], dict[str, str | None]] = {}
        for row in part:
            key = tuple(row[k] for k in keys)
            if key in index:
                ambiguous.add(key)
            index[key] = row
        indexes.append(index)
    seen = set().union(*(set(index) for index in indexes))
    joined = []
    for key in indexes[0]:
        if key in ambiguous or any(key not in index for index in indexes[1:]):
            continue
        merged: dict[str, str | None] = {}
        for index in indexes:
            merged.update(index[key])
        joined.append(merged)
    return joined, len(seen) - len(joined)


def _source_code(status: int) -> str:
    return {0: "sap_rfc_unreachable", 401: "sap_rfc_auth_failed", 403: "sap_rfc_forbidden",
            404: "sap_rfc_service_not_found"}.get(status, "sap_rfc_call_failed")


def _read_error(exc: HttpStatus | _Fault) -> Exception:
    if isinstance(exc, _Fault):
        if exc.rfc_authority:
            return SourceError("sap_rfc_function_not_authorized")
        return AssetReadError(FAULT_CODES.get(exc.name, "sap_rfc_read_failed"))
    if exc.status in (0, 401, 403, 404):
        return SourceError(_source_code(exc.status))
    return AssetReadError({429: "throttled", 503: "throttled"}.get(exc.status, "sap_rfc_read_failed"))
