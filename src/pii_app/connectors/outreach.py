"""Outreach records through the REST API v2 (gap T98). Standard library only (no extra).

A person signs in in the web UI (OAuth 2.0 authorization code with PKCE, jobs/oauth.py): the
source keeps their refresh token, and every scan reads as that person. Outreach issues a new
refresh token with each access token and the old one stops working, so the new one is written
back to the source (connectors.base.replace_secret; web W43d). A mounted secret file is never
rewritten: a job file's token works for one run only (docs/runbooks/outreach.md). The workers of
one ledger run share the run's token, refreshed one at a time (connectors/tokens.py, gap T117 S9b).

One asset per resource type (prospects, accounts, opportunities, mailings, calls, users), read
as a table, as connectors/salesforce.py reads an object: a record's attributes are the columns,
the records the rows, through sql.rows_result. Relationships (ids of other records) are not
read. Mailings carry the email subject and body: scanned as cell text, never stored.

- Listing asks each selected resource for one record: one the token has no scope for (403) is
  not listed, and counted; none readable fails the source (outreach_forbidden).
- Modes: sampled | full | metadata_only. Outreach has no field list, so the columns are the
  attributes of the first record, and metadata_only reads that one record's attribute names
  (its values are not scanned). A sample is the newest by updatedAt, then the oldest by
  createdAt. Pages follow JSON:API links.next, which must stay under api_url/api/v2/.
- The token goes to api_url only (https); redirects are never followed (connectors/http.py).
- Needs outbound access to Outreach: an air-gapped site cannot use it.
- Errors carry fixed codes, never tokens, record ids or values.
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
from . import tokens
from .base import AssetReadError, AssetRef, SourceError, read_secret, replace_secret
from .http import Http, HttpStatus, check_endpoint
from .sql import name_candidates, rows_result

API_URL = "https://api.outreach.io"
RESOURCES = ("prospects", "accounts", "opportunities", "mailings", "calls", "users")
SCOPES = tuple(f"{r}.read" for r in RESOURCES)
ATTRIBUTE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,99}$")
PAGE = 100


class OutreachConnector:
    kind = "outreach"
    resample = True  # records change in place: never skipped as unchanged (gap O1)

    def __init__(self, *, client_id: str, client_secret_secret: str, refresh_token_secret: str,
                 redirect_uri: str, include: list[str] | None = None,
                 exclude: list[str] | None = None, mode: str = "sampled",
                 sample_rows: int = 1000, api_url: str = API_URL,
                 mask: Callable[[str], str] = lambda name: name,
                 sleep: Callable[[float], None] | None = None):
        self.api_url = check_endpoint(api_url, "outreach_endpoint_not_https")
        self.client_id, self.redirect_uri = client_id, redirect_uri
        self.client_secret_secret, self.refresh_token_secret = client_secret_secret, refresh_token_secret
        self.include = include if include is not None else list(RESOURCES)
        self.exclude = exclude or []
        self.mode, self.sample_rows = mode, sample_rows
        self.mask = mask
        self.retention_rules: list[Any] = []  # set by the runner (gap O3)
        self.now_ms = 0
        self.stats = {"objects": 0, "objects_not_permitted": 0, "throttled_retries": 0}
        self._http = Http(self.stats, sleep)
        self._token: str | None = None
        self._refresh: str | None = None  # the newest refresh token this run was given

    # --- HTTP -------------------------------------------------------------------------
    def _authenticate(self, refused: str | None = None) -> str:
        """The access token: this connector's own, else from the run's keeper when one is set
        (a ledger run's workers share one, gap T117 S9b), else refreshed here. refused: the
        token the API just answered 401 to."""
        if self._token and self._token != refused:
            return self._token
        keeper = tokens.current()
        if keeper is not None:
            name = f"outreach\0{self.api_url}\0{self.client_id}\0{self.refresh_token_secret}"
            self._token = keeper.access_token(name, self._grant, refused)
        else:
            self._token = self._grant(None).access
        return self._token

    def _grant(self, newest: str | None) -> tokens.Grant:
        """One refresh, from newest (the run's newest refresh token) or else this connector's."""
        refresh = newest or self._refresh or read_secret(self.refresh_token_secret,
                                                         "outreach_secret_unreadable")
        secret = read_secret(self.client_secret_secret, "outreach_secret_unreadable")
        body = urllib.parse.urlencode({
            "grant_type": "refresh_token", "refresh_token": refresh, "client_id": self.client_id,
            "client_secret": secret, "redirect_uri": self.redirect_uri}).encode()
        request = urllib.request.Request(f"{self.api_url}/oauth/token", data=body,
                                         headers={"Accept": "application/json"}, method="POST")
        try:
            data = json.loads(self._http.send(request))
            token = str(data["access_token"])
        except HttpStatus as exc:
            raise SourceError("outreach_unreachable" if exc.status == 0
                              else "outreach_auth_failed") from None
        except (ValueError, KeyError, TypeError):
            raise SourceError("outreach_auth_failed") from None
        rotated = data.get("refresh_token")
        if not (isinstance(rotated, str) and rotated):
            rotated = None
        else:  # the old one stops working: keep the new one
            self._refresh = rotated
            replace_secret(self.refresh_token_secret, rotated)
        lifetime = data.get("expires_in")
        seconds = float(lifetime) if isinstance(lifetime, (int, float)) and lifetime > 0 else 3600.0
        return tokens.Grant(token, seconds, rotated)

    def _get(self, url: str) -> dict[str, Any]:
        """GET an API v2 URL as JSON; on 401 (the access token ended), once more with a new one."""
        if not url.startswith(f"{self.api_url}/api/v2/"):
            raise HttpStatus(1)  # a paging link elsewhere: the token stays on the API
        refused = None
        for attempt in range(2):
            token = self._authenticate(refused)
            request = urllib.request.Request(url, headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.api+json"})
            try:
                return cast(dict[str, Any], json.loads(self._http.send(request)))
            except HttpStatus as exc:
                if exc.status != 401 or attempt:
                    raise
                refused = token
            except ValueError:
                raise HttpStatus(1) from None  # not JSON (or cut at the size cap)
        raise HttpStatus(401)  # not reached: the second 401 is raised above

    def _url(self, resource: str, **query: str) -> str:
        return f"{self.api_url}/api/v2/{resource}?{urllib.parse.urlencode(query)}"

    # --- listing ----------------------------------------------------------------------
    def _selected(self, name: str) -> bool:
        def matches(patterns: list[str]) -> bool:
            return any(fnmatch.fnmatch(name.lower(), p.lower()) for p in patterns)

        return matches(self.include) and not matches(self.exclude)

    def list_assets(self) -> Iterator[AssetRef]:
        names, refused = [], 0
        for name in RESOURCES:
            if not self._selected(name):
                continue
            try:
                self._get(self._url(name, **{"page[size]": "1", "count": "false"}))
            except HttpStatus as exc:
                if exc.status not in (403, 404):
                    raise SourceError(_source_code(exc)) from None
                refused += 1  # no scope for it: not listed
                continue
            names.append(name)
        self.stats["objects_not_permitted"] = refused
        if not names and refused:
            raise SourceError("outreach_forbidden")
        for name in names:
            self.stats["objects"] += 1
            yield AssetRef(locator=name, filename=f"{name}.sqltable",
                           digest=f"outreach:{self.mode}", metadata={"kind": "table"})

    def refs_for(self, locators: list[str]) -> list[AssetRef]:  # no change watch for records
        raise SourceError("watch_not_supported")

    # --- reading ----------------------------------------------------------------------
    def _resource(self, ref: AssetRef) -> str:
        if ref.locator not in RESOURCES:
            raise AssetReadError("sql_table_unreadable")
        return ref.locator

    def probe(self, ref: AssetRef) -> None:
        """Read one record (for `sources test`)."""
        try:
            self._get(self._url(self._resource(ref), **{"page[size]": "1", "count": "false"}))
        except HttpStatus as exc:
            raise _read_error(exc) from None

    def read(self, ref: AssetRef) -> bytes:
        raise AssetReadError("sql_tables_are_read_as_rows")

    def scan(self, ref: AssetRef) -> tuple[list[Document], str, dict[str, Any]]:
        """(documents, coverage, extra metadata) for one resource, as SqlConnector.scan."""
        name = self._resource(ref)
        try:
            first = self._get(self._url(name, **{"page[size]": "1"}))
        except HttpStatus as exc:
            raise _read_error(exc) from None
        records = first.get("data") or []
        columns = [c for c in ((records[0].get("attributes") or {}) if records else {})
                   if ATTRIBUTE.match(c)]
        count = (first.get("meta") or {}).get("count")
        extra: dict[str, Any] = {"columns": len(columns),
                                 "column_names": sorted(self.mask(c) for c in columns)}
        if self.mode == "metadata_only":
            candidates = [{"column": self.mask(c), "entity": entity}
                          for c in columns for entity in name_candidates(c)]
            return [], "metadata_only", {**extra, "name_based_candidates": candidates}
        if not columns:
            return [], "full", {**extra, "rows_total": 0}
        total = count if isinstance(count, int) else None
        if total is not None:
            to_read = total if self.mode == "full" else min(total, self.sample_rows)
            if to_read * len(columns) > MAX_CELLS:
                raise ScanError("sql_table_too_large")  # refused before reading
        try:
            rows = self._rows(name, columns, total)
        except HttpStatus as exc:
            raise _read_error(exc) from None
        # without a count (Outreach may leave it out), the rows read are the total, estimated
        return rows_result([(c, "TEXT") for c in columns], rows,
                           total if total is not None else len(rows), total is None, "full",
                           extra, mask=self.mask, retention_rules=self.retention_rules,
                           now_ms=self.now_ms)

    def _rows(self, name: str, columns: list[str], total: int | None) -> list[tuple[Any, ...]]:
        """Every record, or the newest by updatedAt and the oldest by createdAt, each once."""
        if self.mode == "full" or (total is not None and total <= self.sample_rows):
            records = self._pages(name, None, None, len(columns))
        else:
            limit = int(self.sample_rows)
            picked: dict[str, dict[str, Any]] = {}
            for index, sort in enumerate(("-updatedAt", "createdAt")):
                want = limit // 2 if index == 0 else limit
                for record in self._pages(name, sort, want, len(columns)):
                    if len(picked) >= limit:
                        break
                    picked.setdefault(str(record.get("id")), record)
            records = list(picked.values())
        return [tuple(_cell((record.get("attributes") or {}).get(c)) for c in columns)
                for record in records]

    def _pages(self, name: str, sort: str | None, want: int | None,
               width: int) -> list[dict[str, Any]]:
        """Records of one resource, following links.next, up to want (None: all); a read
        past the cell limit is refused (no count was given to refuse it before)."""
        query = {"page[size]": str(PAGE if want is None else max(1, min(PAGE, want))),
                 "count": "false", **({"sort": sort} if sort else {})}
        url: str | None = self._url(name, **query)
        records: list[dict[str, Any]] = []
        while url and (want is None or len(records) < want):
            page = self._get(url)
            records.extend(page.get("data") or [])
            if len(records) * width > MAX_CELLS:
                raise ScanError("sql_table_too_large")
            following = (page.get("links") or {}).get("next")
            url = str(following) if following else None
        return records if want is None else records[:want]


def _cell(value: Any) -> Any:
    """An attribute as a cell: lists and objects as JSON text, so their values are scanned."""
    return json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict)) else value


def _source_code(exc: HttpStatus) -> str:
    return {0: "outreach_unreachable", 401: "outreach_auth_failed",
            403: "outreach_forbidden"}.get(exc.status, "outreach_list_failed")


def _read_error(exc: HttpStatus) -> Exception:
    if exc.status in (0, 401):
        return SourceError(_source_code(exc))
    return AssetReadError({403: "permission_denied", 404: "asset_vanished",
                           429: "throttled", 503: "throttled"}.get(exc.status, "sql_read_failed"))
