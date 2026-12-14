"""Firebase as a source (gap T101): Cloud Firestore, Authentication users, Cloud Storage files and
the Realtime Database of one project, through Google's REST APIs. Standard library and the
`cryptography` core dependency only (no extra).

A service account signs in: its JSON key comes from a secret file, and the token request is a JWT
signed here (gdrive.signed_assertion) for the scopes of the parts chosen. Read-only is the
service account's roles (docs/runbooks/firebase.md: Cloud Datastore Viewer, Firebase
Authentication Viewer, Storage Object Viewer, Firebase Realtime Database Viewer); the scanner
only lists, queries and downloads.

Parts (each on by default). A part the project has not set up (the API answers not found) is
counted in stats["parts_not_set_up"]; when none of the chosen parts is set up, the source fails
(firebase_project_missing).

- Firestore: one asset per collection id (firestore/<id>): the top-level collections, and the
  subcollection ids found under the first PROBE_DOCUMENTS documents of each (once per id,
  PROBE_DEPTH levels down). An asset is read as a collection group: every collection with that
  id, at any depth. Modes as MongoDB: sampled (the first sample_rows documents by name;
  Firestore's automatic ids are random, so the first by id are a fair sample), full (refused
  past the extraction limit) and metadata_only (field paths). Each document's fields become one
  JSON line through the JSONL extraction (extract/structured.py): a finding's location is a
  field path, never a document's id. Numbers and timestamps become text; bytes are left out and
  counted (partial:binary_fields_skipped); references (other documents' paths) are left out.
- Users: one asset (auth/users): the accounts through the Identity Toolkit admin API
  (accounts:batchGet), each a JSON line: email, phone, names, provider details, custom claims.
  Password hashes and salts are never kept.
- Storage: one asset per file in the project's bucket (storage/<name>; the bucket named, or
  <project>.firebasestorage.app, then <project>.appspot.com), md5 and size as the change token,
  with the include/exclude and supported-type rules of S3 and Drive.
- Realtime Database: one asset per top-level key (rtdb/<key>); each child is a JSON line (a
  child that is a plain value under its own key). Sampled reads the first sample_rows children
  by key. The database URL must be on firebaseio.com or firebasedatabase.app.
- Collections, users and database keys change in place: every run reads them again.
- Asset metadata holds the part and the bucket only: names come from the locator, which the
  store masks.
- The token goes only to the token, Firestore, Identity Toolkit and Storage endpoints and the
  database's host (connectors/http.py: https only, redirects never followed, 429/503 retried).
  Needs outbound access to Google (no air gap).
- Errors carry fixed codes, never the key, a token, a name, an id or a value.
"""

import fnmatch
import json
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any

from ..extract.core import MAX_BYTES, extract_documents
from ..schema import Document, ScanError
from .base import AssetReadError, AssetRef, Selection, SourceError, read_secret
from .gdrive import signed_assertion
from .http import LOCAL_HOSTS, Http, HttpStatus, capped, check_endpoint
from .mongodb import _paths
from .sql import name_candidates

PARTS = ("firestore", "users", "storage", "realtime_database")
SCOPES = {
    "firestore": ["https://www.googleapis.com/auth/datastore"],
    "users": ["https://www.googleapis.com/auth/identitytoolkit"],
    "storage": ["https://www.googleapis.com/auth/devstorage.read_only"],
    "realtime_database": ["https://www.googleapis.com/auth/firebase.database",
                          "https://www.googleapis.com/auth/userinfo.email"],
}
DATABASE_HOSTS = (".firebaseio.com", ".firebasedatabase.app")
PAGE = 300  # Firestore documents per query
USERS_PAGE = 1000  # accounts:batchGet's most
PROBE_DOCUMENTS = 5  # documents of a collection asked for their subcollections
PROBE_DEPTH = 3
SECRET_USER_FIELDS = {"passwordHash", "salt"}
_LEFT_OUT = object()  # a value not kept in the document


class _NotSetUp(Exception):
    """The project has not set up this part."""


def check_database_url(url: str) -> str:
    """gap T101: the Realtime Database URL without a trailing slash: https, on a Firebase
    database host (127.0.0.1 or localhost for tests), with no path, query or user."""
    url = check_endpoint(url, "firebase_endpoint_not_https")
    parts = urllib.parse.urlsplit(url)
    if parts.hostname in LOCAL_HOSTS:
        return url
    if (not parts.hostname or not parts.hostname.endswith(DATABASE_HOSTS) or parts.path
            or parts.query or parts.fragment or parts.username or parts.port):
        raise SourceError("firebase_host_unexpected")
    return url


def _value(value: Any, skipped: list[int]) -> Any:
    """A Firestore typed value as plain JSON: bytes left out (counted in skipped[0]),
    references left out, numbers and timestamps as JSON numbers and text."""
    if not isinstance(value, dict):
        return _LEFT_OUT
    if "mapValue" in value:
        return _fields((value["mapValue"] or {}).get("fields") or {}, skipped)
    if "arrayValue" in value:
        items = [_value(item, skipped) for item in (value["arrayValue"] or {}).get("values") or []]
        return [item for item in items if item is not _LEFT_OUT]
    if "bytesValue" in value:
        skipped[0] += 1
        return _LEFT_OUT
    if "nullValue" in value:
        return None
    if "booleanValue" in value:
        return bool(value["booleanValue"])
    if "integerValue" in value:
        try:
            return int(value["integerValue"])
        except (TypeError, ValueError):
            return str(value["integerValue"])
    if "doubleValue" in value:
        return value["doubleValue"]
    if "geoPointValue" in value:
        point = value["geoPointValue"] or {}
        return {"latitude": point.get("latitude"), "longitude": point.get("longitude")}
    for kind in ("stringValue", "timestampValue"):
        if kind in value:
            return str(value[kind])
    return _LEFT_OUT  # referenceValue (a document path) and kinds unknown here


def _fields(fields: dict[str, Any], skipped: list[int]) -> dict[str, Any]:
    out = {}
    for name, item in fields.items():
        plain = _value(item, skipped)
        if plain is not _LEFT_OUT:
            out[str(name)] = plain
    return out


def _user(account: dict[str, Any]) -> dict[str, Any]:
    """One account without its password hash and salt; custom claims read as JSON."""
    out = {key: value for key, value in account.items() if key not in SECRET_USER_FIELDS}
    claims = out.get("customAttributes")
    if isinstance(claims, str):
        try:
            out["customAttributes"] = json.loads(claims)
        except ValueError:
            pass  # kept as the text it is
    return out


def _children(key: str, value: Any) -> list[Any]:
    """A database key's children as JSON lines: an object child as it is, a plain child under
    its own key; a plain value at the top under the top key."""
    if isinstance(value, list):
        value = {str(index): item for index, item in enumerate(value) if item is not None}
    if not isinstance(value, dict):
        return [] if value is None else [{key: value}]
    return [child if isinstance(child, dict) else {name: child}
            for name, child in sorted(value.items())]


class FirebaseConnector:
    kind = "firebase"
    resample = True  # collections, users and database keys change in place (gap O1)

    def __init__(self, *, project_id: str, credentials_secret: str, firestore: bool = True,
                 users: bool = True, storage: bool = True, realtime_database: bool = True,
                 database: str = "(default)", database_url: str | None = None,
                 storage_bucket: str | None = None, include: list[str] | None = None,
                 exclude: list[str] | None = None, file_include: list[str] | None = None,
                 file_exclude: list[str] | None = None, mode: str = "sampled",
                 sample_rows: int = 1000, mask: Callable[[str], str] = lambda name: name,
                 firestore_url: str = "https://firestore.googleapis.com",
                 auth_url: str = "https://identitytoolkit.googleapis.com",
                 storage_url: str = "https://storage.googleapis.com",
                 token_url: str = "https://oauth2.googleapis.com/token",
                 sleep: Callable[[float], None] | None = None):
        chosen = {"firestore": firestore, "users": users, "storage": storage,
                  "realtime_database": realtime_database}
        self.parts = [part for part in PARTS if chosen[part]]
        if not self.parts:
            raise SourceError("firebase_no_part_chosen")
        self.project_id, self.credentials_secret = project_id, credentials_secret
        self.database, self.storage_bucket = database, storage_bucket
        self.database_url = check_database_url(
            database_url or f"https://{project_id}-default-rtdb.firebaseio.com")
        self.include, self.exclude = include or ["*"], exclude or []
        self.files = Selection(file_include, file_exclude)
        self.mode, self.sample_rows, self.mask = mode, sample_rows, mask
        self.firestore_url = check_endpoint(firestore_url, "firebase_endpoint_not_https")
        self.auth_url = check_endpoint(auth_url, "firebase_endpoint_not_https")
        self.storage_url = check_endpoint(storage_url, "firebase_endpoint_not_https")
        self.token_url = check_endpoint(token_url, "firebase_endpoint_not_https")
        self.stats = {"collections": 0, "parts_not_set_up": 0, "binary_fields_skipped": 0,
                      "skipped_unsupported": 0, "throttled_retries": 0}
        self._http = Http(self.stats, sleep)
        self._token: str | None = None
        self._token_until = 0.0
        self._root = f"projects/{project_id}/databases/{database}/documents"

    # --- HTTP -------------------------------------------------------------------------
    def _token_value(self) -> str:
        if self._token and time.monotonic() < self._token_until:
            return self._token
        raw = read_secret(self.credentials_secret, "firebase_credentials_unreadable")
        try:
            key = json.loads(raw)
        except ValueError:
            raise SourceError("firebase_credentials_invalid") from None
        if not isinstance(key, dict):
            raise SourceError("firebase_credentials_invalid")
        scope = " ".join(s for part in self.parts for s in SCOPES[part])
        assertion = signed_assertion(key, self.token_url, None, int(time.time()), scope=scope,
                                     invalid="firebase_credentials_invalid")
        body = urllib.parse.urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                       "assertion": assertion}).encode()
        try:
            data = json.loads(self._http.send(urllib.request.Request(
                self.token_url, data=body, method="POST")))
            self._token = str(data["access_token"])
            lifetime = float(data.get("expires_in", 3600))
        except HttpStatus as exc:
            raise SourceError("firebase_unreachable" if exc.status == 0
                              else "firebase_auth_failed") from None
        except (ValueError, KeyError, TypeError):
            raise SourceError("firebase_auth_failed") from None
        self._token_until = time.monotonic() + max(lifetime - 300, 60)
        return self._token

    def _send(self, url: str, body: Any = None) -> bytes:
        """GET (or POST a JSON body) with the bearer token; on 401, once more with a new token."""
        data = None if body is None else json.dumps(body).encode()
        for attempt in range(2):
            headers = {"Authorization": f"Bearer {self._token_value()}"}
            if data is not None:
                headers["Content-Type"] = "application/json"
            request = urllib.request.Request(url, data=data, headers=headers,
                                             method="GET" if data is None else "POST")
            try:
                return self._http.send(request)
            except HttpStatus as exc:
                if exc.status != 401 or attempt:
                    raise
                self._token = None
        raise HttpStatus(401)  # not reached: the second 401 is raised above

    def _stream(self, url: str) -> Iterator[bytes]:
        """gap T136: _send's GET a block at a time; a token that ended early is replaced once,
        before the body starts (never mid-body, so a file is one download)."""
        for attempt in range(2):
            chunks = self._http.stream(urllib.request.Request(
                url, headers={"Authorization": f"Bearer {self._token_value()}"}))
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

    def _json(self, url: str, body: Any = None) -> Any:
        return json.loads(self._send(url, body))

    # --- listing ----------------------------------------------------------------------
    def _wanted(self, name: str) -> bool:
        def matches(patterns: list[str]) -> bool:
            return any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns)

        return matches(self.include) and not matches(self.exclude)

    def list_assets(self) -> Iterator[AssetRef]:
        listers = {"firestore": self._list_firestore, "users": self._list_users,
                   "storage": self._list_storage, "realtime_database": self._list_database}
        set_up = 0
        for part in self.parts:
            try:
                yield from listers[part]()
            except _NotSetUp:
                self.stats["parts_not_set_up"] += 1
                continue
            except HttpStatus as exc:
                raise SourceError(_source_code(exc)) from None
            except (ValueError, KeyError, TypeError, AttributeError):
                raise SourceError("firebase_list_failed") from None
            set_up += 1
        if not set_up:
            raise SourceError("firebase_project_missing")

    def _row_ref(self, locator: str, filename: str, part: str) -> AssetRef:
        self.stats["collections"] += 1
        return AssetRef(locator=locator, filename=filename, digest=f"firebase:{self.mode}",
                        metadata={"kind": "collection", "part": part})

    def _collection_ids(self, document: str) -> list[str]:
        """The ids of the collections directly under a document ("" for the database's root)."""
        parent = f"{self._root}/{document}" if document else self._root
        url = f"{self.firestore_url}/v1/{_quote(parent)}:listCollectionIds"
        ids: list[str] = []
        body: dict[str, Any] = {"pageSize": 300}
        while True:
            page = self._json(url, body)
            ids.extend(str(cid) for cid in page.get("collectionIds") or [])
            token = page.get("nextPageToken")
            if not token:
                return ids
            body = {**body, "pageToken": str(token)}

    def _query(self, parent: str, query: dict[str, Any]) -> list[dict[str, Any]]:
        """runQuery under a document ("" for the root): the documents it returned."""
        base = f"{self._root}/{parent}" if parent else self._root
        items = self._json(f"{self.firestore_url}/v1/{_quote(base)}:runQuery",
                           {"structuredQuery": query})
        if not isinstance(items, list):
            raise ValueError("not a list")
        return [item["document"] for item in items
                if isinstance(item, dict) and isinstance(item.get("document"), dict)]

    def _relative(self, name: Any) -> str:
        prefix = self._root + "/"
        if not isinstance(name, str) or not name.startswith(prefix):
            raise ValueError("a document outside the database")
        return name[len(prefix):]

    def _list_firestore(self) -> Iterator[AssetRef]:
        try:
            top = self._collection_ids("")
        except HttpStatus as exc:
            if exc.status == 404:
                raise _NotSetUp from None
            raise
        found, pending = set(top), [("", cid, 1) for cid in top]
        while pending:
            parent, cid, depth = pending.pop(0)
            for document in self._query(parent, {
                    "from": [{"collectionId": cid}], "select": {"fields": [{"fieldPath": "__name__"}]},
                    "limit": PROBE_DOCUMENTS}):
                for sub in self._collection_ids(self._relative(document.get("name"))):
                    if sub not in found:  # each id probed once: its documents share a shape
                        found.add(sub)
                        if depth < PROBE_DEPTH:
                            pending.append((self._relative(document.get("name")), sub, depth + 1))
        for cid in sorted(found):
            if self._wanted(cid):
                yield self._row_ref(f"firestore/{cid}", f"{cid}.firestore", "firestore")

    def _list_users(self) -> Iterator[AssetRef]:
        try:
            self._users_page(1, None)  # set up, and readable
        except HttpStatus as exc:
            if exc.status in (400, 404):  # 400: CONFIGURATION_NOT_FOUND (Authentication off)
                raise _NotSetUp from None
            raise
        yield self._row_ref("auth/users", "users.firebase-auth", "users")

    def _buckets(self) -> list[str]:
        return ([self.storage_bucket] if self.storage_bucket else
                [f"{self.project_id}.firebasestorage.app", f"{self.project_id}.appspot.com"])

    def _objects_page(self, bucket: str, token: str | None) -> dict[str, Any]:
        params = {"fields": "nextPageToken,items(name,size,md5Hash,updated,generation)"}
        if token:
            params["pageToken"] = token
        url = (f"{self.storage_url}/storage/v1/b/{urllib.parse.quote(bucket, safe='')}/o?"
               f"{urllib.parse.urlencode(params)}")
        page = self._json(url)
        if not isinstance(page, dict):
            raise ValueError("not an object")
        return page

    def _list_storage(self) -> Iterator[AssetRef]:
        for bucket in self._buckets():
            try:
                page = self._objects_page(bucket, None)
            except HttpStatus as exc:
                if exc.status == 404:
                    continue  # no such bucket: the next name
                raise
            while True:
                for item in page.get("items") or []:
                    name = str(item.get("name", ""))
                    if not name or name.endswith("/"):
                        continue  # a folder placeholder
                    if self.files.wanted(name, self.stats):
                        yield self._file_ref(bucket, name, item)
                token = page.get("nextPageToken")
                if not token:
                    return
                page = self._objects_page(bucket, str(token))
        raise _NotSetUp

    @staticmethod
    def _file_ref(bucket: str, name: str, item: dict[str, Any]) -> AssetRef:
        metadata: dict[str, Any] = {"kind": "file", "part": "storage", "bucket": bucket,
                                    "size_bytes": int(item.get("size") or 0)}
        if str(item.get("generation") or "").isdigit():  # gap T136: the version listed
            metadata["generation"] = str(item["generation"])
        try:
            metadata["modified_ms"] = int(datetime.fromisoformat(
                str(item.get("updated", "")).replace("Z", "+00:00")).timestamp() * 1000)
        except ValueError:
            pass  # unknown: retention reports clock_unavailable, not 1970
        return AssetRef(locator=f"storage/{name}", filename=PurePosixPath(name).name,
                        digest=f"{item.get('md5Hash', '')}:{item.get('size', '')}",
                        metadata=metadata)

    def _list_database(self) -> Iterator[AssetRef]:
        try:
            top = self._database_get("", shallow=True)
        except HttpStatus as exc:
            if exc.status == 404:
                raise _NotSetUp from None
            raise
        for key in sorted(top) if isinstance(top, dict) else []:
            if self._wanted(str(key)):
                yield self._row_ref(f"rtdb/{key}", f"{key}.rtdb", "realtime_database")

    def refs_for(self, locators: list[str]) -> list[AssetRef]:  # no change watch here
        raise SourceError("watch_not_supported")

    # --- reading rows -----------------------------------------------------------------
    def _firestore_total(self, cid: str) -> int | None:
        query = {"structuredAggregationQuery": {
            "structuredQuery": {"from": [{"collectionId": cid, "allDescendants": True}]},
            "aggregations": [{"alias": "n", "count": {}}]}}
        try:
            items = self._json(f"{self.firestore_url}/v1/{_quote(self._root)}:runAggregationQuery",
                               query)
            return int(items[0]["result"]["aggregateFields"]["n"]["integerValue"])
        except HttpStatus as exc:
            if exc.status in (0, 401, 403):
                raise
            return None  # the count only says how much a sample covers
        except (ValueError, KeyError, TypeError, IndexError):
            return None

    def _firestore_rows(self, cid: str, limit: int | None, skipped: list[int]) -> Iterator[Any]:
        """The documents of every collection with this id, by name, PAGE at a time."""
        last, read = None, 0
        while limit is None or read < limit:
            size = PAGE if limit is None else min(PAGE, limit - read)
            query: dict[str, Any] = {
                "from": [{"collectionId": cid, "allDescendants": True}],
                "orderBy": [{"field": {"fieldPath": "__name__"}, "direction": "ASCENDING"}],
                "limit": size}
            if last is not None:
                query["startAt"] = {"values": [{"referenceValue": last}], "before": False}
            documents = self._query("", query)
            for document in documents:
                yield _fields(document.get("fields") or {}, skipped)
            read += len(documents)
            if len(documents) < size:
                return
            last = str(documents[-1].get("name"))

    def _users_page(self, size: int, token: str | None) -> dict[str, Any]:
        params = {"maxResults": str(size)}
        if token:
            params["nextPageToken"] = token
        page = self._json(f"{self.auth_url}/v1/projects/{urllib.parse.quote(self.project_id)}"
                          f"/accounts:batchGet?{urllib.parse.urlencode(params)}")
        if not isinstance(page, dict):
            raise ValueError("not an object")
        return page

    def _users(self, limit: int | None, more: list[bool]) -> Iterator[Any]:
        token, read = None, 0
        while limit is None or read < limit:
            size = USERS_PAGE if limit is None else min(USERS_PAGE, limit - read)
            page = self._users_page(size, token)
            accounts = page.get("users") or []
            for account in accounts:
                yield _user(account)
            read += len(accounts)
            token = page.get("nextPageToken")
            if not token or not accounts:
                return
        more[0] = True  # stopped at the sample, with accounts left

    def _database_get(self, key: str, *, shallow: bool = False,
                      first: int | None = None) -> Any:
        path = urllib.parse.quote(key, safe="")
        params = {}
        if shallow:
            params["shallow"] = "true"
        if first is not None:
            params.update(orderBy='"$key"', limitToFirst=str(first))
        url = f"{self.database_url}/{path}.json"
        data = self._send(f"{url}?{urllib.parse.urlencode(params)}" if params else url)
        if len(data) > MAX_BYTES:
            raise ScanError("collection_too_large")  # refused, never cut short
        return json.loads(data)

    def _database_rows(self, key: str, limit: int | None) -> tuple[Iterator[Any], int | None]:
        try:
            shallow = self._database_get(key, shallow=True)
            total: int | None = len(shallow) if isinstance(shallow, dict) else 1
        except ScanError:
            total = None  # too many children to count
        if limit is not None and (total is None or total > limit):
            value = self._database_get(key, first=limit)
        else:
            value = self._database_get(key)
        return iter(_children(key, value)), total

    def _rows(self, ref: AssetRef, limit: int | None, skipped: list[int],
              more: list[bool]) -> tuple[Iterator[Any], int | None]:
        part, name = ref.metadata.get("part"), ref.locator.split("/", 1)[-1]
        if part == "firestore":
            return self._firestore_rows(name, limit, skipped), self._firestore_total(name)
        if part == "users":
            return self._users(limit, more), None
        if part == "realtime_database":
            return self._database_rows(name, limit)
        raise AssetReadError("read_failed")

    def probe(self, ref: AssetRef) -> None:
        """Read one document, or the file (for `sources test`)."""
        if ref.metadata.get("kind") == "file":
            self.read(ref)
            return
        try:
            rows, _ = self._rows(ref, 1, [0], [False])
            next(rows, None)
        except (AssetReadError, SourceError, ScanError):
            raise
        except HttpStatus as exc:
            raise _asset_error(exc, "collection_read_failed") from None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise AssetReadError("collection_read_failed") from None

    def scan(self, ref: AssetRef) -> tuple[list[Document], str, dict[str, Any]]:
        """(documents, coverage, extra metadata) for one collection id, the users or a
        database key."""
        limit = None if self.mode == "full" else self.sample_rows
        skipped, more = [0], [False]
        try:
            rows, total = self._rows(ref, limit, skipped, more)
            if self.mode == "metadata_only":
                fields: set[str] = set()
                for row in rows:
                    _paths(row, "", fields)
                candidates = [{"column": self.mask(path), "entity": entity}
                              for path in sorted(fields)
                              for entity in name_candidates(path.rsplit("/", 1)[-1])]
                return [], "metadata_only", {"field_names": sorted(self.mask(p) for p in fields),
                                             "name_based_candidates": candidates,
                                             "documents_total": total}
            lines, size = [], 0
            for row in rows:
                line = json.dumps(row, ensure_ascii=False)
                size += len(line.encode()) + 1
                if size > MAX_BYTES:  # refused, never cut short
                    raise ScanError("collection_too_large")
                lines.append(line)
        except (AssetReadError, SourceError, ScanError):
            raise
        except HttpStatus as exc:
            raise _asset_error(exc, "collection_read_failed") from None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise AssetReadError("collection_read_failed") from None
        self.stats["binary_fields_skipped"] += skipped[0]
        documents = list(extract_documents("\n".join(lines).encode(), f"{ref.filename}.jsonl",
                                           ocr=False)) if lines else []
        read = len(lines)
        if limit is not None and (more[0] or (total is not None and read < total)):
            coverage = f"sampled:{read}/{total}" if total is not None else f"sampled:{read}/{read}+"
        elif skipped[0]:
            coverage = "partial:binary_fields_skipped"
        else:
            coverage = "full"
        return documents, coverage, {"documents_total": total, "documents_read": read,
                                     "binary_fields_skipped": skipped[0]}

    # --- reading files ----------------------------------------------------------------
    def read(self, ref: AssetRef) -> bytes:
        if ref.metadata.get("kind") != "file":
            raise AssetReadError("collections_are_read_as_documents")
        if ref.metadata.get("size_bytes", 0) > MAX_BYTES:
            raise AssetReadError("file_size_limit")  # not downloaded
        data = capped(self.stream(ref))
        if len(data) > MAX_BYTES:
            raise AssetReadError("file_size_limit")
        return data

    def stream(self, ref: AssetRef) -> Iterator[bytes]:
        """gap T136 (infra T5): a Storage file's bytes a block at a time; past MAX_BYTES, a file
        of a streamed type is read in parts through the encrypted spool (jobs/files.py), as S3's.
        Only the generation listed (ifGenerationMatch), so a file replaced since fails
        (asset_changed) instead of mixing versions."""
        if ref.metadata.get("kind") != "file":
            raise AssetReadError("collections_are_read_as_documents")
        bucket, name = str(ref.metadata.get("bucket", "")), ref.locator.removeprefix("storage/")
        url = (f"{self.storage_url}/storage/v1/b/{urllib.parse.quote(bucket, safe='')}/o/"
               f"{urllib.parse.quote(name, safe='')}?alt=media")
        generation = str(ref.metadata.get("generation") or "")
        if generation.isdigit():
            url += f"&ifGenerationMatch={generation}"
        try:
            yield from self._stream(url)
        except HttpStatus as exc:
            if exc.status == 412:
                raise AssetReadError("asset_changed") from None
            raise _asset_error(exc, "read_failed") from None


def _quote(path: str) -> str:
    return urllib.parse.quote(path, safe="/()")


def _source_code(exc: HttpStatus) -> str:
    return {0: "firebase_unreachable", 401: "firebase_auth_failed", 403: "firebase_access_denied",
            429: "firebase_throttled"}.get(exc.status, "firebase_list_failed")


def _asset_error(exc: HttpStatus, default: str) -> Exception:
    if exc.status in (0, 401):
        return SourceError(_source_code(exc))
    return AssetReadError({403: "permission_denied", 404: "asset_vanished", 429: "throttled",
                           503: "throttled"}.get(exc.status, default))
