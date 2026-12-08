"""The Data Inventory (web W62): where personal data lives in the scheduled sources, one row per
system and, opened, one row per object (table, collection, file, record file, or a mailbox's
messages rolled up into one row). Built on what scans already record; no value ever.

Rules (docs/designs/data-inventory.md, cited there as D12-D44 and DD3-DD22):
- Objects count only while the source's latest listing names them (store._listed_now).
- A finding stands when current, or unverified because its object's latest read was incomplete.
  "Needs action" counts current findings nobody marked not sensitive (the Findings tab's set);
  types seen only in unverified findings show marked "not seen in the latest read".
- Risk is the highest tier of the standing findings nobody marked not sensitive; with none, a
  metadata-only object whose column names suggest data types is "column_names_only", otherwise
  "none_found". Never "low" for nothing found: zero findings never means no personal data.
- "Not fully read" means failed, partly read or column names only; sampled reads are their own
  state ("sampled"), not counted.
- Object type and shape are derived here in one table (DERIVATION below) and nowhere else.
- Two per-source caches, keyed on the source's newest finished run id and built inside the
  request that needs them: the derived object rows of an opened system, and a small summary
  (shapes, object types) for grouping systems. Counts and risk are always read live, so a
  "not sensitive" mark shows at once.
- web W114 (the Data Ecosystem design): a system also carries its family (dashboard.FAMILIES),
  the shape most of its objects have, and its size, the sum of the sizes its connector recorded
  (size_bytes; a table has none) with how many objects had one; an object its size and, for a
  table, its records (rows_total). Uploaded files are listed apart (upload_files), never added
  into the systems' counts (web K15).
- web W115 (the Data Ecosystem redesign): an object's discovery status in three groups
  (STATUSES: discovered = read in full or sampled, partly read = partly or column names only,
  failed), counted and filterable on a system's page and the Data Objects tab; a data type's
  standing findings (count) for the elements dialog; the Data Objects tab also carries a page's
  findings, read for that page's systems only.
"""

from __future__ import annotations

import re
import threading
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from ..audit.keys import KeyRing
from ..jobs.jobs import tier_for
from ..policy.catalog import CATEGORIES, CUSTOM_CATEGORY, pack_labels_for, type_name
from ..policy.policy import RESTRICTED
from ..store.store import COMPLETE_COVERAGES, Store
from .overview import category_of

PAGE = 200
GROUPS = ("kind", "shape", "object_type", "regulation")
OBJECT_GROUPS = ("shape", "object_type", "regulation")
RISK_RANK = {"RESTRICTED": 0, "CONFIDENTIAL": 1, "column_names_only": 2, "none_found": 3}
COVERAGE_ORDER = ("failed", "partial", "metadata_only", "sampled", "complete")  # worst first
NONE_LISTED = "none_listed"  # web W65: scanned, but no object in its latest listing
NOT_FULLY_READ = ("failed", "partial", "metadata_only")
RUN_STATES = {"running": "scanning", "resumed": "scanning", "paused": "paused",
              "stopped": "stopped", "failed": "failed", "abandoned": "failed"}

# Shape of a file by its (lower-case) extension. tests/unit/test_inventory.py fails when an
# extension extraction reads (extract/core.ALLOWED) has no shape here.
SHAPES = {
    **dict.fromkeys((".csv", ".xlsx", ".xls", ".parquet", ".avro"), "structured"),
    **dict.fromkeys((".json", ".jsonl", ".xml", ".yaml", ".yml", ".eml", ".msg", ".html", ".htm",
                     ".dcm"),
                    "semi_structured"),
    **dict.fromkeys((".pdf", ".docx", ".doc", ".pptx", ".ppt", ".rtf", ".txt", ".md", ".log", ".png", ".jpg",
                     ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp", ".heic", ".heif", ".svg"),
                    "unstructured"),
    ".zip": "mixed",
}


def coverage_class(coverage: str) -> str:
    if coverage in COMPLETE_COVERAGES:
        return "complete"
    if coverage.startswith("sampled:"):
        return "sampled"
    if coverage == "metadata_only":
        return "metadata_only"
    return "failed" if coverage.startswith("failed:") else "partial"


STATUSES = ("discovered", "partly_read", "failed")  # web W115


def status_of(worst: str) -> str:
    """web W115: an object's discovery status from its worst read (a mailbox's worst message)."""
    if worst in ("complete", "sampled"):
        return "discovered"
    return "failed" if worst == "failed" else "partly_read"


def _status_counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    tally = Counter(status_of(r["coverage"]["worst"]) for r in rows)
    return {s: tally.get(s, 0) for s in STATUSES}


def derive(locator: str, metadata: dict[str, Any], source_kind: str) -> tuple[str, str]:
    """(object type, shape), in this order: the asset's own kind (table, collection), a
    copybook (mainframe records), a mail source, then the masked locator's extension."""
    kind = metadata.get("kind")
    if kind == "table":
        return "table", "structured"
    if kind == "collection":
        return "collection", "semi_structured"
    if "copybook" in metadata:
        return "record_file", "structured"
    if source_kind == "m365mail":
        return "message", "semi_structured"
    if source_kind == "logs":  # gap T144: app.log.1, app.log.2.gz are read as their log's type
        return "file", SHAPES.get(str(metadata.get("suffix") or ""), "unknown")
    name = locator.rsplit("/", 1)[-1].lower()
    extension = name[name.rfind("."):] if "." in name else ""
    if extension in (".eml", ".msg"):
        return "message", "semi_structured"
    return "file", SHAPES.get(extension, "unknown")


def mailbox_of(locator: str) -> str:
    """A mail asset's mailbox: the masked locator's part before the first "/" (the mail
    connector writes mailbox/message-id; test_m365mail_connector pins that format)."""
    return locator.split("/", 1)[0]


# --- what still stands, per row ------------------------------------------------------

@dataclass
class Standing:
    labels: set[str] = field(default_factory=set)
    counts: Counter[str] = field(default_factory=Counter)  # entity -> standing findings
    current: set[str] = field(default_factory=set)
    unverified: set[str] = field(default_factory=set)
    candidates: set[str] = field(default_factory=set)  # from column names; never a finding
    needs_action: int = 0

    def add(self, row: dict[str, Any]) -> None:
        if row["suppressed"]:
            return
        self.labels.add(row["internal_label"])
        self.counts[row["entity"]] += row["count"]
        (self.current if row["current"] else self.unverified).add(row["entity"])
        if row["current"]:
            self.needs_action += row["count"]

    def merge(self, other: Standing) -> None:
        self.labels |= other.labels
        self.counts.update(other.counts)
        self.current |= other.current
        self.unverified |= other.unverified
        self.candidates |= other.candidates
        self.needs_action += other.needs_action

    @property
    def risk(self) -> str:
        if self.labels:
            return tier_for(self.labels)
        return "column_names_only" if self.candidates else "none_found"

    @property
    def found(self) -> set[str]:
        return self.current | self.unverified

    def types(self) -> list[dict[str, Any]]:
        """Data types, risk tier first then most findings: current, then seen only in earlier
        reads (unverified), then suggested by column names."""
        def item(entity: str, **flags: bool) -> dict[str, Any]:
            return {"entity": entity, "name": type_name(entity), "category": category_of(entity),
                    "count": self.counts[entity],  # web W115: standing findings of this type
                    "unverified": False, "from_column_names": False, **flags}

        def order(entity: str) -> tuple[int, int, str]:
            return (0 if entity in _RESTRICTED else 1, -self.counts[entity], type_name(entity))

        return ([item(e) for e in sorted(self.current, key=order)]
                + [item(e, unverified=True) for e in sorted(self.unverified - self.current, key=order)]
                + [item(e, from_column_names=True)
                   for e in sorted(self.candidates - self.found, key=type_name)])

    def regulations(self) -> list[str]:
        """Candidate regulations of the data types found (built packs only); column-name
        suggestions add none: they are not detections."""
        labels: set[str] = set()
        for entity in self.found:
            labels.update(pack_labels_for(entity))
        return sorted(labels)

    def holds_any(self, entities: Iterable[str]) -> bool:
        return bool((self.found | self.candidates) & set(entities))


_RESTRICTED = set(RESTRICTED)


def _coverage_view(classes: Counter[str], raw: Iterable[str]) -> dict[str, Any]:
    if not sum(classes.values()):
        # web W65: a source scanned but with nothing listed (its run failed before listing, or
        # is still running) was never read: never "complete", always not fully read.
        return {"worst": NONE_LISTED, "counts": {c: 0 for c in COVERAGE_ORDER}, "sample": None,
                "not_fully_read": True}
    worst = next(c for c in COVERAGE_ORDER if classes.get(c))
    sampled = next((c for c in raw if c.startswith("sampled:")), None)
    read, _, total = (sampled or "sampled:/").removeprefix("sampled:").partition("/")
    return {"worst": worst, "counts": {c: classes.get(c, 0) for c in COVERAGE_ORDER},
            "sample": {"read": read, "total": total} if sampled else None,
            "not_fully_read": any(classes.get(c) for c in NOT_FULLY_READ)}


# --- per-source caches ----------------------------------------------------------------

@dataclass
class ObjectBase:
    key: str  # asset id, or "mailbox:<masked mailbox>"
    name: str  # masked locator, or the masked mailbox
    object_type: str
    shape: str
    asset_ids: list[str]
    coverage: list[str]
    read_ms: list[int]
    size_bytes: int | None = None  # web W114: as the connector recorded it; a mailbox's sum
    records: int | None = None  # web W114: a table's rows_total
    last_run: str | None = None  # web W131: the run of its newest read (a mailbox's newest message)
    columns: dict[str, int] | None = None  # web W132: a table's columns listed and read (columns_of)
    sap_read: dict[str, Any] | None = None  # safe connector/consistency details; never credentials


def _size(metadata: dict[str, Any]) -> int | None:
    size = metadata.get("size_bytes")
    return int(size) if isinstance(size, int) and not isinstance(size, bool) and size >= 0 else None


def _records(metadata: dict[str, Any]) -> int | None:
    rows = metadata.get("rows_total")
    return int(rows) if isinstance(rows, int) and not isinstance(rows, bool) and rows >= 0 else None


def _sap_read(metadata: dict[str, Any]) -> dict[str, Any] | None:
    """Whitelist operator fields from SAP asset metadata; never expose source keys or secrets."""
    plan = metadata.get("sap_scan_plan")
    if not isinstance(plan, dict) or not isinstance(plan.get("product"), str):
        return None
    result: dict[str, Any] = {key: plan[key] for key in
                              ("product", "contract_version", "mode", "bounded", "resumable", "resume_key_required",
                               "resume_strategy",
                               "consistent_snapshot", "partitioning")
                              if isinstance(plan.get(key), (str, bool))}
    result["checkpoint_available"] = any(
        isinstance(metadata.get(key), str) and bool(metadata[key])
        for key in ("odata_checkpoint", "sql_checkpoint"))
    consistency = metadata.get("consistency")
    if consistency in ("best_effort", "consistent"):
        result["consistency"] = consistency
    available = metadata.get("record_identity_available")
    if isinstance(available, bool):
        result["record_identity_available"] = available
    ordered = metadata.get("stable_key_ordering")
    if isinstance(ordered, bool):
        result["stable_key_ordering"] = ordered
    missing = metadata.get("records_without_identity")
    if isinstance(missing, int) and not isinstance(missing, bool) and missing >= 0:
        result["records_without_identity"] = missing
    return result


_lock = threading.Lock()
_objects: dict[str, tuple[str | None, list[ObjectBase]]] = {}
_summaries: dict[str, tuple[str | None, dict[str, Counter[str]]]] = {}


def _derive_objects(store: Store, source_id: str, source_kind: str) -> list[ObjectBase]:
    rows = store.inventory_assets(source_id)
    if source_kind != "m365mail":
        out = []
        for r in rows:
            metadata = r["asset_metadata"] or {}
            object_type, shape = derive(r["locator"], metadata, source_kind)
            columns = columns_of(metadata, r["coverage"])
            out.append(ObjectBase(r["id"], r["locator"], object_type, shape, [r["id"]],
                                  [r["coverage"]], [r["read_ms"]] if r["read_ms"] else [],
                                  _size(metadata), _records(metadata), r["run_id"],
                                  {"listed": columns["listed"], "read": columns["read"]}
                                  if columns else None, _sap_read(metadata)))
        return out
    mailboxes: dict[str, ObjectBase] = {}
    for r in rows:
        box = mailbox_of(r["locator"])
        entry = mailboxes.setdefault(box, ObjectBase(f"mailbox:{box}", box, "mailbox",
                                                     "semi_structured", [], [], []))
        entry.asset_ids.append(r["id"])
        entry.coverage.append(r["coverage"])
        if r["read_ms"]:
            if r["read_ms"] >= max(entry.read_ms, default=0):
                entry.last_run = r["run_id"]
            entry.read_ms.append(r["read_ms"])
        size = _size(r["asset_metadata"] or {})
        if size is not None:
            entry.size_bytes = (entry.size_bytes or 0) + size
    return list(mailboxes.values())


def objects_of(store: Store, source_id: str, source_kind: str, run_id: str | None) -> list[ObjectBase]:
    """A source's derived object rows, cached until its newest finished run changes."""
    with _lock:
        cached = _objects.get(source_id)
        if cached is not None and cached[0] == run_id:
            return cached[1]
    built = _derive_objects(store, source_id, source_kind)
    with _lock:
        _objects[source_id] = (run_id, built)
    return built


# web W129 (the user's choice 2026-12-05): a data element is a column (W121), so elements read
# are counted for tables only, the objects whose connector records their column names
SKIPPED_COLUMNS = ("binary_columns_skipped", "compound_fields_skipped")


def columns_of(metadata: dict[str, Any], coverage: str) -> Counter[str]:
    """A table's columns: "listed" (every column its connector named), "read" (those its
    latest read took values from: none for column names only or a failed read, never a skipped
    binary or compound column) and "tables" (1). Empty for an object that is not a table."""
    names = metadata.get("column_names")
    if not isinstance(names, list):
        return Counter()
    klass = coverage_class(coverage)
    skipped = {c for key in SKIPPED_COLUMNS for c in metadata.get(key) or []}
    read = 0 if klass in ("metadata_only", "failed") else len(set(names) - skipped)
    return Counter({"tables": 1, "listed": len(names), "read": read})


def summary_of(store: Store, source_id: str, source_kind: str,
               run_id: str | None) -> dict[str, Counter[str]]:
    """A source's shapes and object types with their object counts, cached the same way.
    Built in one pass without keeping the object rows. web W111: also its objects by coverage
    class (a mailbox by its worst-read message), for the Overview's Discovery Coverage.
    web W129: its tables' columns listed and read (columns_of)."""
    with _lock:
        cached = _summaries.get(source_id)
        if cached is not None and cached[0] == run_id:
            return cached[1]
    shapes: Counter[str] = Counter()
    types: Counter[str] = Counter()
    coverage: Counter[str] = Counter()
    size: Counter[str] = Counter()  # web W114: "bytes", and the "files" that had a size
    elements: Counter[str] = Counter()  # web W129: a table's columns, "listed" and "read"
    assets_now = store.inventory_assets(source_id)
    for r in assets_now:
        known = _size(r["asset_metadata"] or {})
        if known is not None:
            size["bytes"] += known
            size["files"] += 1
        elements.update(columns_of(r["asset_metadata"] or {}, r["coverage"]))
    if source_kind == "m365mail":
        boxes: dict[str, int] = {}
        for r in assets_now:
            rank = COVERAGE_ORDER.index(coverage_class(r["coverage"]))
            box = mailbox_of(r["locator"])
            boxes[box] = min(boxes.get(box, rank), rank)
        shapes["semi_structured"], types["mailbox"] = len(boxes), len(boxes)
        coverage.update(COVERAGE_ORDER[rank] for rank in boxes.values())
    else:
        for r in assets_now:
            object_type, shape = derive(r["locator"], r["asset_metadata"] or {}, source_kind)
            shapes[shape] += 1
            types[object_type] += 1
            coverage[coverage_class(r["coverage"])] += 1
    built = {"shape": +shapes, "object_type": +types, "coverage": +coverage, "size": size,
             "elements": elements}
    with _lock:
        _summaries[source_id] = (run_id, built)
    return built


def clear_caches() -> None:
    with _lock:
        _objects.clear()
        _summaries.clear()


# --- systems --------------------------------------------------------------------------

@dataclass
class Filters:
    types: list[str] = field(default_factory=list)  # any of
    kind: str | None = None
    shape: str | None = None
    object_type: str | None = None
    regulation: str | None = None
    q: str = ""
    high_risk: bool = False
    not_fully_read: bool = False
    # web W119: business context; application is an id or "none", hosting a value or "not_set"
    application: str | None = None
    organization: str | None = None
    department: str | None = None
    hosting: str | None = None


def _context_view(name: str, kind: str, contexts: dict[str, dict[str, Any]],
                  apps: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """web W119: a source's application (with its organization and department), hosting (an
    admin's value, else one its connector makes certain, marked derived) and residency."""
    from .dashboard import DERIVED_HOSTING  # dashboard imports this module

    context = contexts.get(name) or {}
    app = apps.get(context.get("application_id") or "")
    hosting = context.get("hosting")
    return {"application": None if app is None else
            {k: app[k] for k in ("id", "name", "organization", "department")},
            "hosting": hosting or DERIVED_HOSTING.get(kind),
            "hosting_derived": hosting is None and kind in DERIVED_HOSTING,
            "residency": context.get("residency")}


def _owner_view(owner: dict[str, Any] | None) -> dict[str, Any] | None:
    return None if owner is None else {"owner": owner["owner"], "set_by": owner["set_by"],
                                       "set_ms": owner["set_ms"]}


def _system_rows(store: Store) -> list[dict[str, Any]]:
    """Every scheduled source and every saved source not yet run, with what stands."""
    standing: dict[str, Standing] = defaultdict(Standing)
    for row in store.inventory_finding_counts():
        standing[row["source_id"]].add(row)
    for row in store.inventory_name_candidates():
        standing[row["source_id"]].candidates.add(row["entity"])
    classes: dict[str, Counter[str]] = defaultdict(Counter)
    times: dict[str, list[int]] = defaultdict(list)
    for row in store.inventory_coverage():
        classes[row["source_id"]][row["coverage_class"]] += row["count"]
        times[row["source_id"]] += [t for t in (row["newest_ms"], row["oldest_ms"]) if t]
    owners = store.source_owners()
    contexts = store.source_contexts()
    apps = {a["id"]: a for a in store.applications()}
    saved = {s["name"]: s for s in store.saved_sources()}
    deleted = store.deleted_sources()
    runs = store.latest_finished_runs()
    out = []
    for source in store.scheduled_sources():
        sid, name = source["id"], source["name"]
        state = ("no_longer_scanned" if name in deleted and name not in saved else "scanned")
        latest = source["latest_run"] or {}
        held = standing[sid]
        out.append({
            "name": name, "source_id": sid, "kind": source["kind"], "state": state,
            "deleted_ms": deleted.get(name) if state == "no_longer_scanned" else None,
            "run_state": RUN_STATES.get(latest.get("status", "")),
            "run": {k: latest.get(k) for k in ("status", "finished_ms", "error_code")} if latest else None,
            "risk": held.risk, "types": held.types(), "needs_action": held.needs_action,
            "regulations": held.regulations(), "owner": _owner_view(owners.get(name)),
            **_context_view(name, source["kind"], contexts, apps),
            "coverage": _coverage_view(classes[sid], []),
            "objects": sum(classes[sid].values()),
            "newest_ms": max(times[sid], default=None), "oldest_ms": min(times[sid], default=None),
            "_standing": held, "_run_id": runs.get(sid),
        })
    known = {row["name"] for row in out}
    for name, item in saved.items():
        if name not in known:
            out.append({"name": name, "source_id": None, "kind": item["kind"],
                        "state": "not_scanned_yet", "deleted_ms": None, "run_state": None,
                        "run": None, "risk": None, "types": [], "needs_action": 0,
                        "regulations": [], "owner": _owner_view(owners.get(name)),
                        **_context_view(name, item["kind"], contexts, apps),
                        "coverage": None, "objects": 0, "newest_ms": None, "oldest_ms": None,
                        "_standing": Standing(), "_run_id": None})
    return out


SHAPE_ORDER = ("structured", "semi_structured", "unstructured", "mixed", "unknown")


def _measures(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    """web W114: a system's family, the shape most of its objects have (ties in SHAPE_ORDER),
    and its size: the sizes its connector recorded, with how many objects had one (None when
    none had: a table's size is never guessed). web W130: its data elements (columns_of)."""
    from .dashboard import FAMILIES  # dashboard imports this module

    family = FAMILIES.get(row["kind"], "other")
    if row["source_id"] is None:
        return {"family": family, "shape": None, "size_bytes": None, "sized": 0, "elements": None}
    summary = summary_of(store, row["source_id"], row["kind"], row["_run_id"])
    shapes = summary["shape"]
    shape = min(shapes, key=lambda s: (-shapes[s], SHAPE_ORDER.index(s))) if shapes else None
    size = summary.get("size", Counter())
    elements = summary.get("elements", Counter())
    return {"family": family, "shape": shape,
            "size_bytes": size["bytes"] if size["files"] else None, "sized": size["files"],
            # web W130: its tables' columns listed and read; None when it holds no table
            "elements": ({k: elements[k] for k in ("tables", "listed", "read")}
                         if elements["tables"] else None)}


def _sort_key(row: dict[str, Any]) -> tuple[int, int, int, str]:
    state = {"scanned": 0, "not_scanned_yet": 1, "no_longer_scanned": 2}[row["state"]]
    if state:
        return (state, 0, 0, row["name"].lower())
    return (0, RISK_RANK.get(row["risk"], 9), -row["needs_action"], row["name"].lower())


def _groups_of(row: dict[str, Any], group: str, summary: dict[str, Counter[str]] | None) -> list[str]:
    if group == "kind":
        return [row["kind"]]
    if group == "regulation":
        return list(row["regulations"])
    return sorted((summary or {}).get(group, {}))


def _public(row: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in row.items() if not k.startswith("_")}


def _estate(matching: list[dict[str, Any]]) -> dict[str, Any]:
    """web W65: the Detection page's totals, from the same rows as the systems list, scanned
    systems only (not yet scanned and no longer scanned add nothing). Coverage is the sum of each
    system's object counts by class; a data type counts the systems where it is found (current
    or unverified, not marked not sensitive) and, apart, those where only a column name suggests
    it, as the Inventory's type filter matches both. Systems, never values."""
    scanned = [r for r in matching if r["state"] == "scanned"]
    coverage: Counter[str] = Counter()
    found: Counter[str] = Counter()
    by_name: Counter[str] = Counter()
    for r in scanned:
        coverage.update(r["coverage"]["counts"])
        held: Standing = r["_standing"]
        found.update(held.found)
        by_name.update(held.candidates - held.found)
    types = sorted(set(found) | set(by_name),
                   key=lambda e: (-found[e], 0 if e in _RESTRICTED else 1, -by_name[e], type_name(e)))
    return {
        "systems_scanned": len(scanned),
        "high_risk": sum(r["risk"] == "RESTRICTED" for r in scanned),
        "not_fully_read": sum(bool(r["coverage"]["not_fully_read"]) for r in scanned),
        "objects": sum(r["objects"] for r in scanned),
        "coverage": {c: coverage.get(c, 0) for c in COVERAGE_ORDER},
        "none_listed": sum(r["coverage"]["worst"] == NONE_LISTED for r in scanned),
        "types": [{"entity": e, "name": type_name(e), "category": category_of(e),
                   "systems": found[e], "column_name_systems": by_name[e]} for e in types],
    }


def inventory(store: Store, filters: Filters, group: str | None = None) -> dict[str, Any]:
    """The systems list: rows (risk first, then not yet scanned, then no longer scanned), the
    three counts under every filter but the two count toggles, groups (a system can count
    under several shapes, object types or regulations), and the freshness range."""
    rows = [{**r, **_measures(store, r)} for r in _system_rows(store)]
    summaries = {r["name"]: summary_of(store, r["source_id"], r["kind"], r["_run_id"])
                 for r in rows if r["source_id"]}
    present = sorted({e for r in rows for e in r["_standing"].found | r["_standing"].candidates},
                     key=type_name)

    def keep(row: dict[str, Any]) -> bool:
        held: Standing = row["_standing"]
        summary = summaries.get(row["name"], {})
        return ((not filters.types or held.holds_any(filters.types))
                and (filters.kind is None or row["kind"] == filters.kind)
                and (filters.shape is None or filters.shape in summary.get("shape", {}))
                and (filters.object_type is None
                     or filters.object_type in summary.get("object_type", {}))
                and (filters.regulation is None or filters.regulation in row["regulations"])
                and (not filters.q or filters.q.lower() in row["name"].lower())
                and in_context(row, filters))

    matching = [r for r in rows if keep(r)]
    counts = {"systems": len(matching),
              "high_risk": sum(r["risk"] == "RESTRICTED" for r in matching),
              "not_fully_read": sum(bool(r["coverage"] and r["coverage"]["not_fully_read"])
                                    for r in matching)}
    shown = [r for r in matching
             if (not filters.high_risk or r["risk"] == "RESTRICTED")
             and (not filters.not_fully_read or (r["coverage"] or {}).get("not_fully_read"))]
    shown.sort(key=_sort_key)
    groups = None
    if group:
        members: dict[str, list[str]] = defaultdict(list)
        for r in shown:
            for g in _groups_of(r, group, summaries.get(r["name"])):
                members[g].append(r["name"])
        groups = {"by": group, "overlap": group != "kind",
                  "items": [{"id": g, "count": len(names), "systems": names}
                            for g, names in sorted(members.items())]}
    scanned = [r["newest_ms"] for r in rows if r["state"] == "scanned" and r["newest_ms"]]
    return {"counts": counts, "estate": _estate(matching), "systems": [_public(r) for r in shown],
            "groups": groups,
            "range": {"newest_ms": max(scanned, default=None), "oldest_ms": min(scanned, default=None)},
            "types_present": [{"entity": e, "name": type_name(e)} for e in present],
            "filters": {"types": filters.types}}


def in_context(row: dict[str, Any], filters: Filters) -> bool:
    """web W119: a system under the business-context filters (all must hold). Application
    "none" keeps the systems in no application; hosting "not_set" those with none."""
    app = row.get("application") or {}
    if filters.application == "none" and app:
        return False
    if filters.application not in (None, "none") and app.get("id") != filters.application:
        return False
    if filters.organization is not None and app.get("organization") != filters.organization:
        return False
    if filters.department is not None and app.get("department") != filters.department:
        return False
    return filters.hosting is None or (row.get("hosting") or "not_set") == filters.hosting


# --- one system's objects ---------------------------------------------------------------

CHOOSABLE_MAX = 1000  # jobs.ScanOptions.objects


def scan_objects(store: Store, name: str) -> dict[str, Any] | None:
    """web W113: what a Scan Now may choose from: the objects the source listed last, by masked
    name (as a run records them), with their kind and, for a table read before, its row count.
    Mail is chosen by mailbox in the source's settings, not here; a source listing more than
    CHOOSABLE_MAX objects is read whole. None for an unknown name."""
    system = next((r for r in _system_rows(store) if r["name"] == name), None)
    if system is None:
        return None
    rows = store.inventory_assets(system["source_id"]) if system["source_id"] else []
    reason = ("mail" if system["kind"] == "m365mail"
              else "too_many" if len(rows) > CHOOSABLE_MAX else None)
    objects = [] if reason else [
        {"name": r["locator"], "object_type": derive(r["locator"], r["asset_metadata"] or {},
                                                     system["kind"])[0],
         "rows": (r["asset_metadata"] or {}).get("rows_total")}
        for r in rows]
    return {"objects": objects, "total": len(rows), "choosable": reason is None and bool(rows),
            "reason": reason}


def _mailbox_labels(saved: dict[str, Any] | None, keyring: KeyRing | None) -> dict[str, str]:
    """For admins: masked mailbox tag -> the configured address of a saved mail source, by
    recomputing the connector's keyed tag (connectors/base.mask_locator). Read time only;
    nothing unmasked is stored."""
    if saved is None or keyring is None:
        return {}
    labels = {}
    for address in (saved.get("settings") or {}).get("mailboxes", []) or []:
        if isinstance(address, str):
            labels[f"[EMAIL#{keyring.fingerprint('EMAIL', address).digest[:8]}]"] = address
    return labels


def system_objects(store: Store, name: str, filters: Filters, group: str | None = None,
                   in_group: str | None = None, offset: int = 0, *, limit: int | None = PAGE,
                   is_admin: bool = False, keyring: KeyRing | None = None,
                   status: str | None = None, found: str | None = None,
                   category: str | None = None, extension: str | None = None) -> dict[str, Any] | None:
    """One system's header and a page of its objects (every object when limit is None, for the
    export), worst first; None for an unknown name. web W115: `statuses` counts the objects
    matching the other filters by discovery status; `status` keeps one of them. web W132 (08b):
    `found` ("yes": findings needing action, "no": none) and `found_counts` likewise; `category`
    keeps the objects holding a standing finding of that category; `extension` keeps the files
    of one extension, and `extensions` counts the source's files by extension."""
    system = next((r for r in _system_rows(store) if r["name"] == name), None)
    if system is None:
        return None
    header = {**_public(system), **_measures(store, system)}
    if system["source_id"] is None:  # a saved source not yet run
        return {"system": header, "objects": [], "total": 0, "offset": 0, "page": PAGE,
                "groups": None, "statuses": dict.fromkeys(STATUSES, 0),
                "found_counts": {"yes": 0, "no": 0}, "extensions": []} | {"system": {**header, "found": None}}
    bases = objects_of(store, system["source_id"], system["kind"], system["_run_id"])
    standing: dict[str, Standing] = defaultdict(Standing)
    for row in store.inventory_finding_counts(system["source_id"], by_asset=True):
        standing[row["asset_id"]].add(row)
    for row in store.inventory_name_candidates(system["source_id"]):
        standing[row["asset_id"]].candidates.add(row["entity"])
    labels = (_mailbox_labels(store.saved_source(name), keyring)
              if is_admin and system["kind"] == "m365mail" else {})
    rows: list[dict[str, Any]] = []
    for base in bases:
        held = Standing()
        for asset_id in base.asset_ids:
            held.merge(standing.get(asset_id, Standing()))
        classes = Counter(coverage_class(c) for c in base.coverage)
        rows.append({
            "key": base.key, "name": labels.get(base.name, base.name),
            "object_type": base.object_type, "shape": base.shape,
            "risk": held.risk, "types": held.types(), "needs_action": held.needs_action,
            "regulations": held.regulations(), "coverage": _coverage_view(classes, base.coverage),
            "newest_ms": max(base.read_ms, default=None), "oldest_ms": min(base.read_ms, default=None),
            "messages": len(base.asset_ids) if base.object_type == "mailbox" else None,
            "size_bytes": base.size_bytes, "records": base.records,  # web W114
            "last_run": base.last_run,  # web W131
            "elements": base.columns,  # web W132: a table's columns listed and read, else None
            "sap_read": base.sap_read,
            "_standing": held,
        })

    def keep(row: dict[str, Any]) -> bool:
        return ((not filters.types or row["_standing"].holds_any(filters.types))
                and (filters.shape is None or row["shape"] == filters.shape)
                and (filters.object_type is None or row["object_type"] == filters.object_type)
                and (filters.regulation is None or filters.regulation in row["regulations"])
                and (not filters.q or filters.q.lower() in row["name"].lower())
                and (category is None or any(t["category"] == category and t["count"] > 0
                                             for t in row["types"]))
                and (extension is None or extension_of(row) == extension)
                and in_context(row, filters))

    def has(row: dict[str, Any]) -> str:  # web W132
        return "yes" if row["needs_action"] > 0 else "no"

    extensions = Counter(e for e in (extension_of(r) for r in rows) if e)
    header["found"] = {"yes": sum(has(r) == "yes" for r in rows),  # web W132: every object's
                       "no": sum(has(r) == "no" for r in rows)}
    matching = [r for r in rows if keep(r)]
    statuses = _status_counts([r for r in matching if found is None or has(r) == found])
    in_status = [r for r in matching if status is None or status_of(r["coverage"]["worst"]) == status]
    found_counts = {"yes": sum(has(r) == "yes" for r in in_status), "no": sum(has(r) == "no" for r in in_status)}
    matching = [r for r in in_status if found is None or has(r) == found]
    matching.sort(key=lambda r: (RISK_RANK[r["risk"]], -r["needs_action"], r["name"].lower()))
    groups = None
    if group:
        def group_ids(row: dict[str, Any]) -> list[str]:
            return list(row["regulations"]) if group == "regulation" else [row[group]]
        tally: Counter[str] = Counter(g for r in matching for g in group_ids(r))
        groups = {"by": group, "overlap": group == "regulation",
                  "items": [{"id": g, "count": n} for g, n in sorted(tally.items())]}
        if in_group is not None:
            matching = [r for r in matching if in_group in group_ids(r)]
    page = matching[offset:] if limit is None else matching[offset:offset + limit]
    return {"system": header, "objects": [_public(r) for r in page], "total": len(matching),
            "offset": offset, "page": limit or PAGE, "groups": groups, "statuses": statuses,
            "found_counts": found_counts,  # web W132
            "extensions": [{"extension": e, "count": n} for e, n in sorted(extensions.items())]}


def extension_of(row: dict[str, Any]) -> str | None:
    """web W132: a file's extension, lower case with its dot (".pdf"), from its masked name;
    None for anything that is not a file or has none."""
    if row["object_type"] != "file":
        return None
    base = row["name"].rsplit("/", 1)[-1]
    if "." not in base.strip("."):
        return None
    extension = "." + base.rsplit(".", 1)[-1].lower()
    return extension if EXTENSION.fullmatch(extension) else None


# --- web W114: every object, and the uploaded files -------------------------------------

LIMITS = (10, 25, 50, 100, 200)  # rows per page the Data Inventory offers
EXTENSION = re.compile(r"\.[a-z0-9]{1,10}")  # web W132
INVENTORY_CATEGORIES = frozenset([c for c, _ in CATEGORIES] + [CUSTOM_CATEGORY[0]])  # web W132


def all_objects(store: Store, q: str = "", offset: int = 0, limit: int = 10, *,
                status: str | None = None, system: str | None = None,
                object_type: str | None = None) -> dict[str, Any]:
    """The Data Objects tab: every object the scanned systems list now, by system then name,
    with its shape, size, records and how its latest read went. From the per-source caches.
    web W115: filtered by system, object type and discovery status (`statuses` counts the
    objects matching the others); the page's rows carry their findings (needs action, risk and
    data types with counts), read for the page's systems only. Uploaded files are not among them."""
    rows: list[dict[str, Any]] = []
    sources: dict[str, str] = {}
    for item in sorted(_system_rows(store), key=lambda r: r["name"].lower()):
        if item["source_id"] is None or (system is not None and item["name"] != system):
            continue
        sources[item["name"]] = item["source_id"]
        for base in sorted(objects_of(store, item["source_id"], item["kind"], item["_run_id"]),
                           key=lambda b: b.name.lower()):
            if q and q.lower() not in base.name.lower() and q.lower() not in item["name"].lower():
                continue
            if object_type is not None and base.object_type != object_type:
                continue
            classes = Counter(coverage_class(c) for c in base.coverage)
            rows.append({
                "system": item["name"], "source_id": item["source_id"], "kind": item["kind"],
                "key": base.key, "name": base.name,
                "object_type": base.object_type, "shape": base.shape,
                "size_bytes": base.size_bytes, "records": base.records,
                "coverage": _coverage_view(classes, base.coverage),
                "newest_ms": max(base.read_ms, default=None), "last_run": base.last_run,  # web W131
                "messages": len(base.asset_ids) if base.object_type == "mailbox" else None,
                "sap_read": base.sap_read,
                "_assets": base.asset_ids,
            })
    statuses = _status_counts(rows)
    if status is not None:
        rows = [r for r in rows if status_of(r["coverage"]["worst"]) == status]
    page = rows[offset:offset + limit]
    standing: dict[str, Standing] = defaultdict(Standing)
    for name in dict.fromkeys(r["system"] for r in page):
        for found in store.inventory_finding_counts(sources[name], by_asset=True):
            standing[found["asset_id"]].add(found)
        for found in store.inventory_name_candidates(sources[name]):
            standing[found["asset_id"]].candidates.add(found["entity"])
    out = []
    for r in page:
        held = Standing()
        for asset_id in r["_assets"]:
            held.merge(standing.get(asset_id, Standing()))
        out.append({**_public(r), "risk": held.risk, "types": held.types(),
                    "needs_action": held.needs_action})
    return {"objects": out, "total": len(rows), "offset": offset, "page": limit,
            "statuses": statuses}


UPLOAD_COVERAGE = ("scanned", "partial", "not_scanned", "failed")


def upload_files(store: Store, q: str = "", offset: int = 0, limit: int = 10,
                 found: str | None = None) -> dict[str, Any]:
    """The uploaded files as one place of their own (web W114): each upload scan's files past
    the draft, newest scan first, with a summary. Findings here are items in files (web K15) and
    are never added to a source's values. Masked names only. web W132 (08b): each file of the
    page carries its items by data type (its latest run's); the summary counts them by category
    and the files with items found ("yes") and with none ("no", scanned files only); `found`
    keeps one of them."""
    files = store.inventory_upload_files()
    shapes: Counter[str] = Counter()
    coverage: Counter[str] = Counter()
    for f in files:
        shapes[_upload_shape(f)] += 1
        coverage[_upload_coverage(f)] += 1

    def has(f: dict[str, Any]) -> str | None:
        if f["stage"] != "done":
            return None
        return "yes" if int(f["findings_count"]) > 0 else "no"

    by_type = store.inventory_upload_type_counts()
    by_category: Counter[str] = Counter()
    for counts in by_type.values():
        for entity, n in counts.items():
            by_category[category_of(entity)] += n
    searched = [f for f in files if not q or q.lower() in f["display_name"].lower()]
    found_counts = {"yes": sum(has(f) == "yes" for f in searched), "no": sum(has(f) == "no" for f in searched)}
    matching = [f for f in searched if found is None or has(f) == found]
    return {
        "summary": {
            "files": len(files), "scans": len({f["scan_id"] for f in files}),
            "size_bytes": sum(int(f["size_bytes"]) for f in files),
            "findings": sum(int(f["findings_count"]) for f in files if f["stage"] == "done"),
            "coverage": {c: coverage.get(c, 0) for c in UPLOAD_COVERAGE},
            "shape": (min(shapes, key=lambda s: (-shapes[s], SHAPE_ORDER.index(s))) if shapes else None),
            "by_category": dict(sorted(by_category.items())),  # web W132
            "found": {"yes": sum(has(f) == "yes" for f in files), "no": sum(has(f) == "no" for f in files)},
        },
        "found_counts": found_counts, "searched": len(searched),  # web W132: every file the search keeps
        "files": [{"file_id": f["id"], "scan_id": f["scan_id"], "scan_name": f["scan_name"],
                   "name": f["display_name"], "shape": _upload_shape(f),
                   "size_bytes": int(f["size_bytes"]), "coverage": _upload_coverage(f),
                   "findings": int(f["findings_count"]) if f["stage"] == "done" else None,
                   "types": _upload_types(by_type.get(f["id"], {})),  # web W132
                   "scanned_ms": f["finished_ms"]}
                  for f in matching[offset:offset + limit]],
        "total": len(matching), "offset": offset, "page": limit,
    }


def _upload_types(counts: dict[str, int]) -> list[dict[str, Any]]:
    """web W132: a file's items by data type, most first, as an object's types read."""
    return [{"entity": e, "name": type_name(e), "category": category_of(e), "count": n}
            for e, n in sorted(counts.items(), key=lambda item: (-item[1], type_name(item[0])))]


def _upload_shape(f: dict[str, Any]) -> str:
    extension = str(f["extension"] or "").lower()
    if extension and not extension.startswith("."):
        extension = f".{extension}"
    return SHAPES.get(extension, "unknown")


def _upload_coverage(f: dict[str, Any]) -> str:
    """A file's coverage as the upload results count it; a file still in the scan (no coverage
    yet) is not scanned."""
    return f["coverage"] if f["coverage"] in UPLOAD_COVERAGE else (
        "partial" if f["coverage"] == "partly_scanned" else "not_scanned")
