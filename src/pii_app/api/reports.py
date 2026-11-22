"""Reports people generate from the Reports page (web W21): four kinds, as CSV or one static
HTML page (print it to PDF), kept in the store with who made them and when.

- summary: one pack's data types, per upload scan (items) and per source (values);
- inventory: every upload scan and source with the data types it holds (a data map);
- record: one scan's redaction, file by file (what was masked, how each copy was checked);
- risk: uploads and sources with sensitive data not redacted, highest risk first (web K16).

Uploads count items and sources count values; the two are never added (web K15). A report
holds counts, masked names, data types, fixed codes and, when asked, each data type's
example shape (web K1); never a value. It is not a compliance certification: every report
says so, and that zero found is not "no personal data" (CLAUDE.md).
"""

import csv
import io
from typing import Any, Literal

from ..jobs.report import _STYLE, _cell, _e, _table, _when
from ..policy.catalog import CUSTOM_EXAMPLE, DATA_TYPES, PACK_LABELS, pack_entities
from ..policy.policy import FRAMEWORKS
from ..store.store import Store, StoreError
from ..transform.results import results
from .overview import category_of, overview

Kind = Literal["summary", "inventory", "record", "risk"]
Format = Literal["csv", "html"]
TITLES = {"summary": "Regulation Summary", "inventory": "Records of Processing",
          "record": "Redaction Record", "risk": "Risk by Source"}
NOTICE = ("Counts of what the scans found. This is not a compliance certification: zero found "
          "does not mean a file or source holds no personal data, and a pack names data types "
          "without establishing that a regulation applies. Upload counts are items (each "
          "occurrence); source counts are values (one per value and location); they are never "
          "added together.")
MAX_SCANS = 500


class ReportError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _type_name(entity: str) -> str:
    return DATA_TYPES[entity][1] if entity in DATA_TYPES else entity.removeprefix("CUSTOM_").replace("_", " ").title()


def _example(entity: str) -> str:
    return DATA_TYPES[entity][3] if entity in DATA_TYPES else CUSTOM_EXAMPLE


def _upload_scans(store: Store) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    out = []
    for scan in store.list_scans(limit=MAX_SCANS):
        if scan["state"] == "draft":
            continue
        try:
            out.append((scan, results(store, scan["id"])))
        except StoreError:
            continue
    return out


def _summary(store: Store, pack: str) -> tuple[str, list[str], list[list[Any]], set[str]]:
    if pack not in PACK_LABELS or pack not in FRAMEWORKS:
        raise ReportError("pack_not_found")
    members = set(pack_entities(pack))
    columns = ["section", "name", "kind", "unit", "found", "redacted", "need_action"]
    rows: list[list[Any]] = []
    seen: set[str] = set()
    for scan, view in _upload_scans(store):
        types = [t for t in view["by_type"] if t["entity"] in members]
        if not types:
            continue
        seen |= {t["entity"] for t in types}
        found = sum(t["detected"] for t in types)
        redacted = sum(t["redacted"] for t in types)
        rows.append(["upload", scan["name"], "upload", "items", found, redacted, found - redacted])
    for source in store.scheduled_sources():
        values = sum(r["count"] for r in source["findings"] if r["entity"] in members)
        if values:
            seen |= {r["entity"] for r in source["findings"] if r["entity"] in members}
            rows.append(["source", source["name"], source["kind"], "values", values, "", values])
    return f"{TITLES['summary']}: {PACK_LABELS[pack]}", columns, rows, seen


def _inventory(store: Store) -> tuple[str, list[str], list[list[Any]], set[str]]:
    columns = ["section", "name", "kind", "data_type", "category", "unit", "count", "redacted"]
    rows: list[list[Any]] = []
    seen: set[str] = set()
    for scan, view in _upload_scans(store):
        for t in view["by_type"]:
            seen.add(t["entity"])
            rows.append(["upload", scan["name"], "upload", _type_name(t["entity"]),
                         category_of(t["entity"]), "items", t["detected"], t["redacted"]])
    for source in store.scheduled_sources():
        by_entity: dict[str, int] = {}
        for r in source["findings"]:
            by_entity[r["entity"]] = by_entity.get(r["entity"], 0) + r["count"]
        if not by_entity:
            rows.append(["source", source["name"], source["kind"], "", "", "values", 0, ""])
        for entity, count in sorted(by_entity.items()):
            seen.add(entity)
            rows.append(["source", source["name"], source["kind"], _type_name(entity),
                         category_of(entity), "values", count, ""])
    return TITLES["inventory"], columns, rows, seen


def _record(store: Store, scan_id: str) -> tuple[str, list[str], list[list[Any]], set[str], list[tuple[str, Any]]]:
    scan = store.get_scan(scan_id)
    if scan is None:
        raise ReportError("scan_not_found")
    view = results(store, scan_id)
    columns = ["section", "name", "coverage", "detected", "redacted", "not_redacted", "awaiting",
               "outcome", "reason"]

    def counts(item: dict[str, Any]) -> list[int]:
        return [item["detected"], item["redacted"], item["not_redacted"], item["awaiting"]]

    rows: list[list[Any]] = [["total", scan["name"], "", *counts(view["totals"]), "", ""]]
    rows += [["data_type", _type_name(t["entity"]), "", *counts(t), "", ""] for t in view["by_type"]]
    rows += [["file", f["name"], f["coverage"] or "not_scanned", *counts(f), f["outcome"],
              f["outcome_reason"] or ""] for f in view["files"]]
    run = view["run"]
    meta = [("Scan", scan["name"]), ("Started by", scan["created_by"]),
            ("Scan finished", _when(scan["finished_ms"])),
            ("Redaction approved by", run["approved_by"] if run else "No redaction job yet"),
            ("Approved", _when(run["approved_ms"]) if run else ""),
            ("Redaction job finished", _when(run["finished_ms"]) if run else ""),
            ("Each redacted copy", "scanned again after writing; a copy in which a value is still "
                                   "found is not kept (outcome and reason per file below)")]
    return f"{TITLES['record']}: {scan['name']}", columns, rows, {t["entity"] for t in view["by_type"]}, meta


def _risk(store: Store, now_ms: int) -> tuple[str, list[str], list[list[Any]], set[str]]:
    view = overview(store, now_ms, 1, max_hotspots=None)
    columns = ["section", "name", "kind", "unit", "not_redacted", "top_category", "risk"]
    rows = [[h["kind"], h["name"], h["source_kind"], h["unit"], h["unredacted"],
             h["top_category"] or "", h["risk"]] for h in view["hotspots"]]
    return TITLES["risk"], columns, rows, set()


# web W21: one report, as CSV or a single static HTML page
def build_report(store: Store, kind: Kind, fmt: Format, now_ms: int, actor: str,
                 pack: str | None = None, scan_id: str | None = None,
                 examples: bool = False) -> tuple[str, str, int]:
    meta: list[tuple[str, Any]] = []
    if kind == "summary":
        if not pack:
            raise ReportError("pack_required")
        title, columns, rows, seen = _summary(store, pack)
    elif kind == "inventory":
        title, columns, rows, seen = _inventory(store)
    elif kind == "record":
        if not scan_id:
            raise ReportError("scan_required")
        title, columns, rows, seen, meta = _record(store, scan_id)
    else:
        title, columns, rows, seen = _risk(store, now_ms)
    example_rows = [[_type_name(e), _example(e)] for e in sorted(seen)] if examples else []
    meta = [("Made by", actor), ("Made", _when(now_ms)), *meta]
    if fmt == "csv":
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(columns)
        writer.writerows([_cell(v) for v in row] for row in rows)
        for name, shape in example_rows:
            writer.writerow([_cell(v) for v in ["example", name, shape]])
        return title, out.getvalue(), len(rows)
    parts = [f"<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>{_e(title)}</title>",
             f"<style>{_STYLE}</style></head><body><h1>{_e(title)}</h1>",
             f"<p class=\"banner\">{_e(NOTICE)}</p>",
             "<dl>" + "".join(f"<dt>{_e(k)}</dt><dd>{_e(v)}</dd>" for k, v in meta) + "</dl>",
             _table(columns, rows) if rows else "<p class=\"note\">Nothing found to report.</p>"]
    if example_rows:
        parts.append("<h2>Masked examples</h2><p class=\"note\">One example shape per data type, "
                     "every character masked. Never a real value.</p>")
        parts.append(_table(["data_type", "example"], example_rows))
    parts.append("</body></html>")
    return title, "".join(parts), len(rows)
