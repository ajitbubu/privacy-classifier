"""Salesforce records through the REST API (gap T54). Standard library only (no extra).

A Connected App with the OAuth 2.0 client-credentials flow enabled signs in at the org's
My Domain URL; its secret comes from a secret file. The app's run-as user is the identity
every query runs as: give it read access to the objects to scan and nothing more.

One asset per object (Account, Contact, a custom object...), read as a table, as
connectors/sql.py reads one: its fields are the columns, its records the rows, and the
rows go through the same rows-to-documents step (column classifier profile, schema drift,
retention by column).

- Modes: sampled | full | metadata_only (field names only). SOQL has no random order, so
  a sample is the newest records by LastModifiedDate and the oldest by CreatedDate.
- Binary fields (base64) are skipped and listed; compound fields (address, location) are
  skipped: each of their parts is a field of its own.
- The token goes only to the login host: the instance URL the token endpoint returns must
  be the same host, and paging links must stay on it (connectors/http.py: https only,
  redirects never followed, throttling retried).
- Needs outbound access to the org: an air-gapped site cannot use it.
- Errors carry fixed codes, never tokens, URLs, record ids or values.

Files (gap T54b), with `files: true`: the latest version of each Salesforce File
(ContentVersion) the run-as user can read, one asset per file at Files/<document id>/<name>,
read as a document (the file's bytes through extraction, as any file source) and skipped when
unchanged: the change token is the version's id and checksum, so a new version is read again.
file_include/file_exclude match the file name; types the extractors cannot read are skipped and
counted; a file over the extraction limit is not downloaded. Not in metadata_only mode.
A renamed file is a new asset (its old name is then no longer listed).
"""

import fnmatch
import json
import re
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any, cast

from ..extract.core import MAX_BYTES, MAX_CELLS
from ..schema import Document, ScanError
from .base import AssetReadError, AssetRef, Selection, SourceError, read_secret, replace_secret
from .http import Http, HttpStatus, capped, check_endpoint
from .sql import name_candidates, rows_result

API_VERSION = "64.0"
# The objects that usually hold personal data, and every custom object.
DEFAULT_INCLUDE = ["Account", "Contact", "Lead", "Case", "Opportunity", "User", "*__c"]
# Object and field API names: only these go into SOQL, never text from the job file.
API_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,79}$")
BINARY_TYPES = {"base64"}
COMPOUND_TYPES = {"address", "location"}
# gap T54b: a record id (15 or 18 characters), the only text from a listing that goes into a path
RECORD_ID = re.compile(r"^[A-Za-z0-9]{15}(?:[A-Za-z0-9]{3})?$")
FILES_SOQL = ("SELECT Id, ContentDocumentId, Title, FileExtension, ContentSize, Checksum, "
              "ContentModifiedDate FROM ContentVersion WHERE IsLatest = true "
              "ORDER BY ContentDocumentId")


class SalesforceConnector:
    kind = "salesforce"
    resample = True  # records change in place: never skipped as unchanged (gap O1)

    def __init__(self, *, login_url: str, client_id: str, client_secret_secret: str,
                 refresh_token_secret: str | None = None,
                 include: list[str] | None = None, exclude: list[str] | None = None,
                 mode: str = "sampled", sample_rows: int = 1000,
                 files: bool = False, file_include: list[str] | None = None,
                 file_exclude: list[str] | None = None,
                 api_version: str = API_VERSION,
                 mask: Callable[[str], str] = lambda name: name,
                 sleep: Callable[[float], None] | None = None):
        self.login_url = check_endpoint(login_url, "salesforce_endpoint_not_https")
        self.client_id, self.client_secret_secret = client_id, client_secret_secret
        # web W43c: a person signed in (the web server flow): their refresh token, else the
        # Connected App's own client credentials flow
        self.refresh_token_secret = refresh_token_secret
        self.include = include if include is not None else list(DEFAULT_INCLUDE)
        self.exclude = exclude or []
        self.mode, self.sample_rows = mode, sample_rows
        # gap T54b: Files as documents, by file name; never in metadata_only mode
        self.files = Selection(file_include, file_exclude) \
            if files and mode != "metadata_only" else None
        self.base = f"/services/data/v{api_version}"
        self.mask = mask
        self.retention_rules: list[Any] = []  # set by the runner (gap O3)
        self.now_ms = 0
        self.stats = {"objects": 0, "files": 0, "binary_columns_skipped": 0, "throttled_retries": 0}
        self._http = Http(self.stats, sleep)
        self._token: str | None = None
        self._instance: str | None = None

    # --- HTTP -------------------------------------------------------------------------
    def _authenticate(self) -> tuple[str, str]:
        if self._token and self._instance:
            return self._token, self._instance
        secret = read_secret(self.client_secret_secret, "salesforce_secret_unreadable")
        grant = {"grant_type": "client_credentials"}
        if self.refresh_token_secret is not None:  # web W43c: as the person who signed in
            grant = {"grant_type": "refresh_token", "refresh_token": read_secret(
                self.refresh_token_secret, "salesforce_secret_unreadable")}
        body = urllib.parse.urlencode({**grant, "client_id": self.client_id,
                                       "client_secret": secret}).encode()
        request = urllib.request.Request(f"{self.login_url}/services/oauth2/token", data=body,
                                         headers={"Accept": "application/json"}, method="POST")
        try:
            data = json.loads(self._http.send(request))
            token, instance = str(data["access_token"]), str(data["instance_url"])
            if self.refresh_token_secret is not None and isinstance(data.get("refresh_token"), str):
                replace_secret(self.refresh_token_secret, data["refresh_token"])  # web W43d: rotated
        except HttpStatus as exc:
            raise SourceError("salesforce_unreachable" if exc.status == 0
                              else "salesforce_auth_failed") from None
        except (ValueError, KeyError, TypeError):
            raise SourceError("salesforce_auth_failed") from None
        instance = check_endpoint(instance, "salesforce_instance_unexpected")
        if _host(instance) != _host(self.login_url):
            raise SourceError("salesforce_instance_unexpected")  # the token stays on one host
        self._token, self._instance = token, instance
        return token, instance

    def _send(self, path: str, accept: str) -> bytes:
        """GET a REST path on the instance; on 401 (a session ended early), once more with a
        new token."""
        if not path.startswith(self.base + "/"):
            raise HttpStatus(1)  # a paging link elsewhere: the token stays on the API
        for attempt in range(2):
            token, instance = self._authenticate()
            request = urllib.request.Request(instance + path, headers={
                "Authorization": f"Bearer {token}", "Accept": accept})
            try:
                return self._http.send(request)
            except HttpStatus as exc:
                if exc.status != 401 or attempt:
                    raise
                self._token = None
        raise HttpStatus(401)  # not reached: the second 401 is raised above

    def _stream(self, path: str, accept: str) -> Iterator[bytes]:
        """gap T135: _send's GET a block at a time; a session that ended early is replaced
        once, before the body starts (never mid-body, so a file is one download)."""
        if not path.startswith(self.base + "/"):
            raise HttpStatus(1)
        for attempt in range(2):
            token, instance = self._authenticate()
            chunks = self._http.stream(urllib.request.Request(instance + path, headers={
                "Authorization": f"Bearer {token}", "Accept": accept}))
            try:
                first = next(chunks, None)
            except HttpStatus as exc:
                if exc.status != 401 or attempt:
                    raise
                self._token = None
                continue
            if first is not None:
                yield first
            yield from chunks
            return

    def _get(self, path: str) -> dict[str, Any]:
        """GET a REST path as JSON."""
        try:
            return cast(dict[str, Any], json.loads(self._send(path, "application/json")))
        except ValueError:
            raise HttpStatus(1) from None  # not JSON (or cut at the size cap)

    def _query(self, soql: str, limit: int | None) -> list[dict[str, Any]]:
        """The records of one SOQL query, following its pages, up to limit (None: all)."""
        page = self._get(f"{self.base}/query?q={urllib.parse.quote(soql, safe='')}")
        records: list[dict[str, Any]] = []
        while True:
            records.extend(page.get("records") or [])
            following = page.get("nextRecordsUrl")
            if page.get("done", True) or not following or (limit is not None
                                                          and len(records) >= limit):
                return records if limit is None else records[:limit]
            page = self._get(str(following))

    # --- listing ----------------------------------------------------------------------
    def _selected(self, name: str) -> bool:
        def matches(patterns: list[str]) -> bool:  # API names ignore case
            return any(fnmatch.fnmatch(name.lower(), p.lower()) for p in patterns)

        return matches(self.include) and not matches(self.exclude)

    def list_assets(self) -> Iterator[AssetRef]:
        try:
            described = self._get(f"{self.base}/sobjects")
        except HttpStatus as exc:
            raise SourceError(_source_code(exc)) from None
        names = sorted(str(item.get("name", "")) for item in described.get("sobjects") or []
                       if item.get("queryable") and item.get("retrieveable"))
        for name in names:
            if not API_NAME.match(name) or not self._selected(name):
                continue
            self.stats["objects"] += 1
            yield AssetRef(locator=name, filename=f"{name}.sqltable",
                           digest=f"salesforce:{self.mode}", metadata={"kind": "table"})
        if self.files is not None:
            yield from self._list_files(self.files)

    def _list_files(self, selection: Selection) -> Iterator[AssetRef]:
        """gap T54b: the latest version of each File the run-as user can read."""
        try:
            versions = self._query(FILES_SOQL, None)
        except HttpStatus as exc:
            raise SourceError(_source_code(exc)) from None
        for version in versions:
            version_id, document_id = str(version.get("Id", "")), str(version.get("ContentDocumentId", ""))
            if not RECORD_ID.match(version_id) or not RECORD_ID.match(document_id):
                continue
            name = _file_name(str(version.get("Title") or ""), str(version.get("FileExtension") or ""))
            if not selection.wanted(name, self.stats):
                continue
            self.stats["files"] += 1
            metadata: dict[str, Any] = {"kind": "file", "version_id": version_id,
                                        "size_bytes": int(version.get("ContentSize") or 0)}
            try:
                metadata["modified_ms"] = int(datetime.fromisoformat(
                    str(version.get("ContentModifiedDate") or "")).timestamp() * 1000)
            except ValueError:
                pass  # unknown: retention reports clock_unavailable, not 1970
            yield AssetRef(locator=f"Files/{document_id}/{name}", filename=name,
                           digest=f"{version_id}:{version.get('Checksum') or ''}", metadata=metadata)

    def refs_for(self, locators: list[str]) -> list[AssetRef]:  # no change watch for records
        raise SourceError("watch_not_supported")

    # --- reading ----------------------------------------------------------------------
    def _object(self, ref: AssetRef) -> str:
        if not API_NAME.match(ref.locator):
            raise AssetReadError("sql_table_unreadable")
        return ref.locator

    def _fields(self, name: str) -> list[tuple[str, str]]:
        """(API name, type) of each field the object describes, in its order."""
        try:
            described = self._get(f"{self.base}/sobjects/{name}/describe")
        except HttpStatus as exc:
            if exc.status in (0, 401):
                raise SourceError(_source_code(exc)) from None
            raise AssetReadError("asset_vanished" if exc.status == 404
                                 else "sql_table_unreadable") from None
        fields = [(str(field.get("name", "")), str(field.get("type", "")).lower())
                  for field in described.get("fields") or []
                  if not field.get("deprecatedAndHidden")]
        fields = [(name, kind) for name, kind in fields if API_NAME.match(name)]
        if not fields:
            raise AssetReadError("sql_table_unreadable")
        return fields

    def probe(self, ref: AssetRef) -> None:
        """Read one record, or the file (for `sources test`)."""
        if ref.metadata.get("kind") == "file":
            self.read(ref)
            return
        name = self._object(ref)
        self._fields(name)
        try:
            self._query(f"SELECT Id FROM {name} LIMIT 1", 1)
        except HttpStatus as exc:
            raise _read_error(exc) from None

    def read(self, ref: AssetRef) -> bytes:
        """gap T54b: a File's bytes (its latest version, as listed). Objects are read as rows."""
        if ref.metadata.get("kind") == "file" and ref.metadata.get("size_bytes", 0) > MAX_BYTES:
            raise AssetReadError("file_size_limit")  # not downloaded
        data = capped(self.stream(ref))
        if len(data) > MAX_BYTES:
            raise AssetReadError("file_size_limit")  # larger than listed
        return data

    def stream(self, ref: AssetRef) -> Iterator[bytes]:
        """gap T135 (infra T5): a File's bytes a block at a time; past MAX_BYTES, a File of a
        streamed type is read in parts through the encrypted spool (jobs/files.py), as S3's.
        The version listed is immutable, so the parts are one version of the File."""
        if ref.metadata.get("kind") != "file":
            raise AssetReadError("sql_tables_are_read_as_rows")
        version_id = str(ref.metadata.get("version_id", ""))
        if not RECORD_ID.match(version_id):
            raise AssetReadError("read_failed")
        try:
            yield from self._stream(f"{self.base}/sobjects/ContentVersion/{version_id}/VersionData",
                                    "application/octet-stream")
        except HttpStatus as exc:
            if exc.status in (0, 401):
                raise SourceError(_source_code(exc)) from None
            raise AssetReadError({403: "permission_denied", 404: "asset_vanished", 429: "throttled",
                                  503: "throttled"}.get(exc.status, "read_failed")) from None

    def scan(self, ref: AssetRef) -> tuple[list[Document], str, dict[str, Any]]:
        """(documents, coverage, extra metadata) for one object, as SqlConnector.scan."""
        name = self._object(ref)
        fields = self._fields(name)
        binary = [field for field, kind in fields if kind in BINARY_TYPES]
        compound = [field for field, kind in fields if kind in COMPOUND_TYPES]
        textual = [(field, kind.upper()) for field, kind in fields
                   if kind not in BINARY_TYPES | COMPOUND_TYPES]
        self.stats["binary_columns_skipped"] += len(binary)
        extra: dict[str, Any] = {
            "columns": len(fields),
            "column_names": sorted(self.mask(field) for field, _ in fields),
            "binary_columns_skipped": sorted(self.mask(field) for field in binary),
            "compound_fields_skipped": sorted(self.mask(field) for field in compound)}

        if self.mode == "metadata_only":
            candidates = [{"column": self.mask(field), "entity": entity}
                          for field, _ in fields for entity in name_candidates(field)]
            return [], "metadata_only", {**extra, "name_based_candidates": candidates}

        whole = "partial:binary_columns_skipped" if binary else "full"
        if not textual:
            return [], whole, {**extra, "rows_total": None}
        try:
            total = int(self._get(f"{self.base}/query?q="
                                  + urllib.parse.quote(f"SELECT COUNT() FROM {name}", safe=""))
                        .get("totalSize") or 0)
            to_read = total if self.mode == "full" else min(total, self.sample_rows)
            if to_read * len(textual) > MAX_CELLS:
                # Refuse before reading: the rows would be held in memory.
                raise ScanError("sql_table_too_large")
            rows = self._rows(name, [field for field, _ in textual],
                              {field for field, _ in fields}, total)
        except HttpStatus as exc:
            raise _read_error(exc) from None
        return rows_result(textual, rows, total, False, whole, extra, mask=self.mask,
                           retention_rules=self.retention_rules, now_ms=self.now_ms)

    def _rows(self, name: str, columns: list[str], available: set[str],
              total: int) -> list[tuple[Any, ...]]:
        """Every record, or the newest by LastModifiedDate and the oldest by CreatedDate
        (the oldest are what retention rules look for), each record once."""
        selected = ", ".join(columns if "Id" in columns else ["Id", *columns])
        if self.mode == "full" or total <= self.sample_rows:
            records = self._query(f"SELECT {selected} FROM {name}", None)
        else:
            limit = int(self.sample_rows)
            orders = [(field, order) for field, order in (("LastModifiedDate", "DESC"),
                                                          ("CreatedDate", "ASC"))
                      if field in available] or [("Id", "ASC")]
            picked: dict[str, dict[str, Any]] = {}
            for index, (field, order) in enumerate(orders):
                want = limit // 2 if index == 0 and len(orders) > 1 else limit
                for record in self._query(f"SELECT {selected} FROM {name} "
                                          f"ORDER BY {field} {order} LIMIT {want}", want):
                    if len(picked) >= limit:
                        break
                    picked.setdefault(str(record.get("Id")), record)
            records = list(picked.values())
        return [tuple(record.get(column) for column in columns) for record in records]


def _file_name(title: str, extension: str) -> str:
    """A File's name for its locator and type detection: the title, with the extension the
    file records added when the title lacks it; "/" (a path separator) never kept."""
    name = (title.strip() or "file").replace("/", "_").replace("\\", "_")
    extension = re.sub(r"[^A-Za-z0-9]", "", extension).lower()[:10]
    if extension and not name.lower().endswith(f".{extension}"):
        name = f"{name}.{extension}"
    return name[:255]


def _host(url: str) -> str:
    return urllib.parse.urlsplit(url).netloc.lower()


def _source_code(exc: HttpStatus) -> str:
    return {0: "salesforce_unreachable", 401: "salesforce_auth_failed",
            403: "salesforce_forbidden"}.get(exc.status, "salesforce_list_failed")


def _read_error(exc: HttpStatus) -> Exception:
    if exc.status in (0, 401):
        return SourceError(_source_code(exc))
    return AssetReadError({403: "permission_denied", 404: "asset_vanished",
                           429: "throttled", 503: "throttled"}.get(exc.status, "sql_read_failed"))
