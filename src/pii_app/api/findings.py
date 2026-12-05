"""The Findings page (web W25): every sensitive item found, across upload scans or across
scheduled sources, with its status, where it is and why it is not redacted.

The two scopes are never mixed in one list or one count (web K15): uploads count items
(occurrences in uploaded files: awaiting, not redacted or redacted, transform/results.py);
sources count values per location, which a scan reports and never changes in place (open,
or marked Not Sensitive by a reviewer).

A row shows the value's shape (web K1: every character masked), never the value. A source's
value has no stored shape, so its row carries the data type's example shape and says so.
"""

import csv
import io
from collections import Counter
from typing import Any, Literal

from ..policy.catalog import (
    CUSTOM_CATEGORY,
    CUSTOM_EXAMPLE,
    DATA_TYPES,
    PACK_LABELS,
    pack_entities,
    pack_labels_for,
    type_name,
)
from ..policy.policy import FRAMEWORKS
from ..store.store import Store
from ..transform.results import outcome_of
from ..transform.spreadsheet import csv_cell

Scope = Literal["uploads", "sources"]
MAX_SCANS = 500        # newest upload scans read; "truncated" says when older ones were left out
MAX_ROWS = 200_000     # rows read before filtering; "truncated" again past this
UPLOAD_STATUSES = ("awaiting", "not_redacted", "redacted")
SOURCE_STATUSES = ("open", "not_sensitive")
NEEDS_ACTION = {"uploads": {"awaiting", "not_redacted"}, "sources": {"open"}}
TOP_TYPES = 6  # web W39: how many data types the Findings page lists by need


def _category(entity: str) -> str:
    return DATA_TYPES[entity][0] if entity in DATA_TYPES else CUSTOM_CATEGORY[0]


def _upload_rows(store: Store) -> tuple[list[dict[str, Any]], bool]:
    rows: list[dict[str, Any]] = []
    scans = [s for s in store.list_scans(limit=MAX_SCANS + 1) if s["state"] != "draft"]
    truncated = len(scans) > MAX_SCANS
    # the occurrences went with the files; Scan Results keeps the counts
    scans = [s for s in scans[:MAX_SCANS] if s["files_state"] == "present"]
    # web W135: every scan's run and rows in a few queries, not two per scan
    runs = store.current_runs([s["id"] for s in scans])
    approvals = {s["id"]: (runs[s["id"]]["approval_id"] if s["id"] in runs else None) for s in scans}
    occurrences = store.upload_occurrences_of(approvals, limit=MAX_ROWS)
    names: dict[str, tuple[str, str, list[str]]] = {}  # per data type, not per row

    def named(entity: str) -> tuple[str, str, list[str]]:
        if entity not in names:
            names[entity] = (type_name(entity), _category(entity), pack_labels_for(entity))
        return names[entity]

    for scan in scans:
        run = runs.get(scan["id"])
        for occ in occurrences.get(scan["id"], []):
            status, reason = outcome_of(run, occ["scan_file_id"], occ["approved_decision"],
                                        occ["kept"])
            name, category, packs = named(occ["entity"])
            rows.append({
                "id": occ["id"], "kind": "upload", "entity": occ["entity"],
                "type_name": name, "category": category,
                "shape": occ["shape"], "shape_is_example": occ["shape"] is None,
                "score": occ["score"], "validation": occ["validation"],
                "detectors": list(occ["detectors"]), "status": status, "reason": reason,
                "style": occ["approved_style"] if status == "redacted" else None,
                "source_id": scan["id"], "source_name": scan["name"], "source_kind": "upload",
                "location": occ["file_name"], "locus": occ["locus"], "file_id": occ["scan_file_id"],
                "found_ms": occ["file_finished_ms"] or scan["finished_ms"] or scan["created_ms"],
                "packs": list(packs),
            })
    return rows, truncated or len(rows) >= MAX_ROWS


def _source_rows(store: Store) -> tuple[list[dict[str, Any]], bool]:
    rows = []
    for item in store.source_findings()[:MAX_ROWS]:
        entity = item["entity"]
        example = DATA_TYPES[entity][3] if entity in DATA_TYPES else CUSTOM_EXAMPLE
        suppressed = item["suppressed_by"] is not None
        rows.append({
            "id": item["id"], "kind": "source", "entity": entity, "type_name": type_name(entity),
            "category": _category(entity), "shape": example, "shape_is_example": True,
            "score": item["score"], "validation": item["validation"],
            "detectors": list(item["detectors"]),
            "status": "not_sensitive" if suppressed else "open",
            "reason": "marked_not_sensitive" if suppressed else "report_only_source",
            "style": None, "source_id": item["source_id"], "source_name": item["source_name"],
            "source_kind": item["source_kind"], "location": item["locator"],
            "locus": item["structural_path"], "file_id": None, "found_ms": item["first_seen_ms"],
            "packs": pack_labels_for(entity),
            "suppression": ({"actor": item["suppressed_by"], "reason": item["suppressed_reason"],
                             "created_ms": item["suppressed_ms"]} if suppressed else None),
        })
    return rows, len(rows) >= MAX_ROWS


def all_rows(store: Store, scope: Scope) -> tuple[list[dict[str, Any]], bool]:
    return _upload_rows(store) if scope == "uploads" else _source_rows(store)


def _matches(row: dict[str, Any], status: str, category: str | None, pack: set[str] | None,
             source: str | None, query: str) -> bool:
    if status == "needs_action":
        if row["status"] not in NEEDS_ACTION[row["kind"] + "s"]:
            return False
    elif status != "all" and row["status"] != status:
        return False
    if category and row["category"] != category:
        return False
    if pack is not None and row["entity"] not in pack:
        return False
    if source and row["source_id"] != source:
        return False
    if query:
        haystack = " ".join([row["source_name"], row["location"], row["type_name"]]).lower()
        if query.lower() not in haystack:
            return False
    return True


# web W25: findings across uploads or across sources
def list_findings(store: Store, scope: Scope, status: str = "needs_action",
                  category: str | None = None, pack: str | None = None,
                  source: str | None = None, query: str = "", offset: int = 0,
                  limit: int = 50) -> dict[str, Any]:
    rows, truncated = all_rows(store, scope)
    pack_set = set(pack_entities(pack)) if pack else None
    statuses = UPLOAD_STATUSES if scope == "uploads" else SOURCE_STATUSES
    # Counts for the tabs and the category buttons follow every filter but their own.
    by_status: Counter[str] = Counter()
    # web W39: the data types with the most findings needing action, under every filter but the tab
    by_type: Counter[str] = Counter()
    first: dict[str, dict[str, Any]] = {}
    needs = NEEDS_ACTION[scope]
    for r in rows:
        if _matches(r, "all", category, pack_set, source, query):
            by_status[r["status"]] += 1
            if r["status"] in needs:
                by_type[r["entity"]] += 1
                first.setdefault(r["entity"], r)
    by_category: dict[str, Counter[str]] = {}
    for r in rows:
        if _matches(r, "all", None, pack_set, source, query):
            by_category.setdefault(r["category"], Counter())[r["status"]] += 1
    matching = [r for r in rows if _matches(r, status, category, pack_set, source, query)]
    names: dict[str, str] = {}
    for r in rows:
        names.setdefault(r["source_id"], r["source_name"])
    return {
        "scope": scope,
        "unit": "items" if scope == "uploads" else "values",
        "status_counts": {s: by_status.get(s, 0) for s in statuses},
        "category_counts": [{"id": c, **{s: counts.get(s, 0) for s in statuses}}
                            for c, counts in sorted(by_category.items())],
        "type_counts": [{"entity": e, "name": first[e]["type_name"], "category": first[e]["category"],
                         "count": n} for e, n in sorted(by_type.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP_TYPES]],
        "sources": [{"id": i, "name": n} for i, n in sorted(names.items(), key=lambda kv: kv[1])],
        "packs": [{"id": fw, "label": PACK_LABELS[fw]} for fw in PACK_LABELS if fw in FRAMEWORKS],
        "total": len(matching),
        "offset": offset,
        "limit": limit,
        "rows": matching[offset:offset + limit],
        "truncated": truncated,
    }


CSV_COLUMNS = ["scope", "status", "reason", "data_type", "category", "shape", "shape_is_example",
               "score", "source", "location", "locus", "found_ms", "packs"]


def export_csv(store: Store, scope: Scope, status: str, category: str | None, pack: str | None,
               source: str | None, query: str) -> str:
    """Every matching row, as CSV: shapes and names only, never a value. A leading = + - @
    is prefixed with ' so a spreadsheet does not run it as a formula."""
    rows, _ = all_rows(store, scope)
    pack_set = set(pack_entities(pack)) if pack else None
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(CSV_COLUMNS)

    for r in rows:
        if _matches(r, status, category, pack_set, source, query):
            writer.writerow([csv_cell(v) for v in (
                scope, r["status"], r["reason"], r["entity"], r["category"], r["shape"],
                r["shape_is_example"], r["score"], r["source_name"], r["location"], r["locus"],
                r["found_ms"], "; ".join(r["packs"]))])
    return out.getvalue()


def finding_detail(store: Store, scope: Scope, finding_id: str) -> dict[str, Any] | None:
    """One row with its history: decisions on an upload finding, or Not Sensitive marks on
    a source's. None when no current finding has that id in that scope."""
    rows, _ = all_rows(store, scope)
    row = next((r for r in rows if r["id"] == finding_id), None)
    if row is None:
        return None
    history: list[dict[str, Any]] = [{"what": "found", "actor": None, "at_ms": row["found_ms"]}]
    if scope == "uploads":
        for event in store.occurrence_decisions(row["source_id"], finding_id):
            what = (f"decision_{event['decision']}" if event["action"] == "set"
                    else "decision_cleared")
            history.append({"what": what, "actor": event["actor"], "at_ms": event["created_ms"]})
    else:
        for event in store.suppression_history(finding_id):
            history.append({"what": "marked_not_sensitive" if event.action == "suppress"
                            else "mark_lifted", "actor": event.actor, "at_ms": event.created_ms})
    return {**row, "history": history}
