"""MongoDB collections as a scheduled source (gap T56). Needs the `mongodb` extra (pymongo).

The connection URL holds a password, so it comes from a secret file. MongoDB has no
read-only connection setting: give the scanner a user with the `read` role on the databases
to scan, and nothing more. Reads prefer a secondary when there is one.

One asset per collection (`database.collection`); the system databases (admin, local,
config), `system.*` collections and views are never listed.

- Modes, as for SQL tables: sampled (MongoDB's $sample), full (every document) and
  metadata_only (field paths only, from a sample; no value is kept). A full read whose
  documents would pass the extraction limit (MAX_BYTES) is read in `_id` ranges instead
  (gap T115, CollectionParts): parts of at most PART_BYTES of JSON lines, in `_id` order,
  each committed on its own; never a snapshot. MongoDB compares `_id` values only within one
  type, so a collection whose `_id`s are of more than one type is refused as before
  (collection_too_large), as is a single document over the limit.
- Each document becomes one line of JSON and goes through the JSONL extraction
  (extract/structured.py): a finding's location is a field path pattern (`*/customer/email`),
  never a document's id. ObjectIds, dates, decimals and UUIDs become text; binary values are
  left out and counted, and the collection is then `partial:binary_fields_skipped`.
- Collections change in place: every run reads them again.
- Not here: schema drift alerts (documents have no fixed columns, and a sample's fields vary
  from run to run) and retention by field.
- Errors carry fixed codes, never the URL, a host, a user or a value.
"""

import fnmatch
import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from ..extract.core import MAX_BYTES, extract_documents
from ..extract.structured import key_name
from ..schema import Document, ScanError
from .base import AssetReadError, AssetRef, Part, Parts, SourceError, read_secret
from .sql import name_candidates

SYSTEM_DATABASES = {"admin", "local", "config"}
# gap T115: bytes of JSON lines a part of a collection read in parts holds; a tenth of the
# one-read cap (a 10 MiB part measured near 1 GB of a worker's memory, a 1 MiB part 108 MB)
PART_BYTES = 1024 * 1024
_SKIPPED = object()  # a binary value: left out of the document


def _plain(value: Any, skipped: list[int]) -> Any:
    """A BSON value as JSON: binary left out (counted in skipped[0]), the rest as text."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            plain = _plain(item, skipped)
            if plain is not _SKIPPED:
                out[str(key)] = plain
        return out
    if isinstance(value, (list, tuple)):
        return [plain for item in value if (plain := _plain(item, skipped)) is not _SKIPPED]
    if isinstance(value, (bytes, bytearray, memoryview)):  # bson.Binary is a bytes
        skipped[0] += 1
        return _SKIPPED
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (Decimal, UUID)):
        return str(value)
    return str(value)  # ObjectId, Decimal128, Timestamp, Regex, Code...


def _paths(value: Any, prefix: str, found: set[str]) -> None:
    """The field paths of a document, as the JSONL extraction names them (list items *)."""
    if isinstance(value, dict):
        for key, item in value.items():
            path = f"{prefix}/{key_name(key)}" if prefix else key_name(key)
            if not isinstance(item, (dict, list)):
                found.add(path)
            _paths(item, path, found)
    elif isinstance(value, list):
        for item in value:
            _paths(item, f"{prefix}/*", found)


class MongoConnector:
    kind = "mongodb"
    resample = True  # documents change in place: never skipped as unchanged (gap O1)

    def __init__(self, url_secret: str, *, databases: list[str] | None = None,
                 include: list[str] | None = None, exclude: list[str] | None = None,
                 mode: str = "sampled", sample_rows: int = 1000,
                 mask: Callable[[str], str] = lambda name: name,
                 client_factory: Callable[[str], Any] | None = None):
        self.url_secret, self.databases = url_secret, databases
        self.include, self.exclude = include or ["*"], exclude or []
        self.mode, self.sample_rows, self.mask = mode, sample_rows, mask
        self.client_factory = client_factory
        self.stats = {"collections": 0, "binary_fields_skipped": 0}
        self._client: Any = None

    # --- connection -------------------------------------------------------------------
    def client(self) -> Any:
        if self._client is not None:
            return self._client
        url = read_secret(self.url_secret, "mongodb_url_secret_unreadable")
        factory = self.client_factory
        if factory is None:
            try:
                import pymongo
            except ImportError:
                raise SourceError("mongodb_driver_missing") from None

            def factory(target: str) -> Any:
                return pymongo.MongoClient(
                    target, readPreference="secondaryPreferred", appname="privacy-scan",
                    serverSelectionTimeoutMS=10_000, connectTimeoutMS=10_000,
                    socketTimeoutMS=60_000)
        try:
            self._client = factory(url)
        except Exception:  # an invalid URL; the message can hold the URL
            raise SourceError("mongodb_url_invalid") from None
        return self._client

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:  # closing is best effort
                pass
            self._client = None

    # --- listing ----------------------------------------------------------------------
    def _selected(self, qualified: str, collection: str) -> bool:
        def matches(patterns: list[str]) -> bool:
            return any(fnmatch.fnmatchcase(qualified, p) or fnmatch.fnmatchcase(collection, p)
                       for p in patterns)

        return matches(self.include) and not matches(self.exclude)

    def list_assets(self) -> Iterator[AssetRef]:
        client = self.client()
        try:
            names = self.databases or [name for name in client.list_database_names()
                                       if name not in SYSTEM_DATABASES]
            found = [(database, collection) for database in names
                     for collection in sorted(client[database].list_collection_names(
                         filter={"type": "collection"}))]
        except Exception as exc:
            raise SourceError(_source_code(exc)) from None
        for database, collection in found:
            locator = f"{database}.{collection}"
            if collection.startswith("system.") or not self._selected(locator, collection):
                continue
            self.stats["collections"] += 1
            yield AssetRef(locator=locator, filename=f"{collection}.mongodb",
                           digest=f"mongodb:{self.mode}",
                           metadata={"kind": "collection", "database": database})

    def refs_for(self, locators: list[str]) -> list[AssetRef]:  # no change watch here
        raise SourceError("watch_not_supported")

    # --- reading ----------------------------------------------------------------------
    def _collection(self, ref: AssetRef) -> Any:
        database = str(ref.metadata["database"])
        return self.client()[database][ref.locator[len(database) + 1:]]

    def probe(self, ref: AssetRef) -> None:
        """Read one document (for `sources test`)."""
        try:
            self._collection(ref).find_one({})
        except SourceError:
            raise
        except Exception as exc:
            raise _read_error(exc) from None

    def catalogue(self, ref: AssetRef) -> dict[str, int | None]:
        """gap T139 (`sources estate`): one collection's figures from its statistics, no document
        read: estimated_document_count and the documents' uncompressed bytes ($collStats
        storageStats.size, every shard's added; indexes left out)."""
        collection = self._collection(ref)
        try:
            rows = int(collection.estimated_document_count())
            stats = list(collection.aggregate([{"$collStats": {"storageStats": {}}}]))
        except SourceError:
            raise
        except Exception as exc:
            raise _read_error(exc) from None
        sizes = [s["storageStats"]["size"] for s in stats
                 if isinstance(s.get("storageStats", {}).get("size"), int)]
        return {"rows": rows, "bytes": sum(sizes) if sizes else None}

    def read(self, ref: AssetRef) -> bytes:
        raise AssetReadError("collections_are_read_as_documents")

    def scan(self, ref: AssetRef) -> tuple["list[Document] | CollectionParts", str, dict[str, Any]]:
        """(documents, coverage, extra metadata) for one collection; for one read in parts
        (gap T115), its CollectionParts instead of the documents."""
        collection = self._collection(ref)
        try:
            total = int(collection.estimated_document_count())
            whole = self.mode == "full" or total <= self.sample_rows
            cursor = (collection.find({}, batch_size=500) if whole and self.mode != "metadata_only"
                      else collection.aggregate([{"$sample": {"size": int(self.sample_rows)}}]))
            if self.mode == "metadata_only":
                fields: set[str] = set()
                for document in cursor:
                    _paths(_plain(document, [0]), "", fields)
                candidates = [{"column": self.mask(path), "entity": entity}
                              for path in sorted(fields)
                              for entity in name_candidates(path.rsplit("/", 1)[-1])]
                return [], "metadata_only", {"field_names": sorted(self.mask(p) for p in fields),
                                             "name_based_candidates": candidates,
                                             "documents_total": total}
            skipped, lines, size = [0], [], 0
            for document in cursor:
                line = json.dumps(_plain(document, skipped), ensure_ascii=False)
                size += len(line.encode()) + 1
                if size > MAX_BYTES:  # never cut short
                    if not whole or self.mode != "full":
                        raise ScanError("collection_too_large")
                    cursor.close()  # gap T115: read again in _id ranges, a part at a time
                    return CollectionParts(self, collection, ref.filename, total,
                                           id_bracket(collection)), "full", {}
                lines.append(line)
        except (ScanError, SourceError):
            raise
        except Exception as exc:
            raise _read_error(exc) from None
        self.stats["binary_fields_skipped"] += skipped[0]
        documents = list(extract_documents("\n".join(lines).encode(), f"{ref.filename}.jsonl",
                                           ocr=False)) if lines else []
        read = len(lines)
        if read < total and not whole:
            coverage = f"sampled:{read}/~{total}"
        elif skipped[0]:
            coverage = "partial:binary_fields_skipped"
        else:
            coverage = "full"
        return documents, coverage, {"documents_total": total, "documents_read": read,
                                     "binary_fields_skipped": skipped[0]}


def _bracket(value: Any) -> str:
    """The type MongoDB compares an _id within: every number is one (gap T115)."""
    name = type(value).__name__
    numeric = isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)
    return "number" if numeric or name in ("Int64", "Decimal128") else name


def id_bracket(collection: Any) -> str:
    """The one type of a collection's _ids, read from its first and last in _id order (the order
    sorts by type first, so the two ends share a type only if every _id does); a collection of
    mixed _id types cannot be read in ranges and is refused, as one too large for one read."""
    ends = [next(iter(collection.find({}, {"_id": 1}).sort("_id", order).limit(1)), None)
            for order in (1, -1)]
    brackets = {_bracket(end["_id"]) for end in ends if end is not None}
    if len(brackets) != 1:
        raise ScanError("collection_too_large")
    return brackets.pop()


@dataclass
class CollectionParts(Parts):
    """gap T115: a collection too large for one read, read in _id order a part at a time: each
    part a new cursor after the last _id read, at most PART_BYTES of JSON lines."""
    connector: "MongoConnector"
    collection: Any
    filename: str
    total: int  # estimated_document_count
    bracket: str
    counted = ("documents_read", "binary_fields_skipped")

    def __post_init__(self) -> None:
        self.per_part = 0
        self.skipped = 0

    @property
    def expected(self) -> int:
        return max(1, -(-self.total // self.per_part)) if self.per_part else 1

    def coverage(self) -> str:
        return "partial:binary_fields_skipped" if self.skipped else "full"

    def metadata(self) -> dict[str, Any]:
        return {"documents_total": self.total}

    def __iter__(self) -> Iterator[Part]:
        last: Any = None
        number = 0
        while True:
            number += 1
            query = {} if last is None else {"_id": {"$gt": last}}
            skipped, size, done = [0], 0, True
            lines: list[str] = []
            try:
                cursor = self.collection.find(query, batch_size=500).sort("_id", 1)
                for document in cursor:
                    if _bracket(document["_id"]) != self.bracket:  # an _id of another type now
                        raise ScanError("collection_too_large")
                    line = json.dumps(_plain(document, skipped), ensure_ascii=False)
                    if size + len(line.encode()) + 1 > min(PART_BYTES, MAX_BYTES):
                        if not lines:  # one document past the limit: never cut short
                            raise ScanError("collection_too_large")
                        done = False
                        break
                    size += len(line.encode()) + 1
                    lines.append(line)
                    last = document["_id"]
                cursor.close()
            except (ScanError, SourceError):
                raise
            except Exception as exc:
                raise _read_error(exc) from None
            self.connector.stats["binary_fields_skipped"] += skipped[0]
            self.skipped += skipped[0]
            self.per_part = self.per_part or len(lines)
            documents = list(extract_documents("\n".join(lines).encode(),
                                               f"{self.filename}.jsonl", ocr=False)) if lines else []
            yield Part(number, documents, {"documents_read": len(lines),
                                           "binary_fields_skipped": skipped[0]}, done)
            if done:
                return


def _source_code(exc: Exception) -> str:
    """A fixed code for a failure of the whole source (pymongo's errors, by name)."""
    name = type(exc).__name__
    if name in ("ServerSelectionTimeoutError", "ConnectionFailure", "AutoReconnect",
                "NetworkTimeout"):
        return "mongodb_unreachable"
    code = getattr(exc, "code", None)
    if code == 18:  # AuthenticationFailed
        return "mongodb_auth_failed"
    if code == 13:  # Unauthorized
        return "mongodb_forbidden"
    return "mongodb_list_failed"


def _read_error(exc: Exception) -> Exception:
    code = _source_code(exc)
    if code in ("mongodb_unreachable", "mongodb_auth_failed"):
        return SourceError(code)
    return AssetReadError("permission_denied" if code == "mongodb_forbidden"
                          else "collection_read_failed")
