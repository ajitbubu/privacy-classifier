"""Inventory report (CSV or HTML): one row per finding, plus one row per asset
without findings. Locators are already masked; detected values are never stored, so
they cannot appear here. Coverage is always shown: zero findings on an asset
that was not fully read is not evidence of no personal data.

Each finding has a status (diff.finding_status) and, when a reviewer marked it
a false positive, the reviewer's name. A suppressed finding stays in the report
and still counts towards its asset's tier. finding_id is what the suppression
API takes.
"""

import csv
import html
from collections import Counter
from collections.abc import Collection, Iterator
from datetime import UTC, datetime
from typing import Any, TextIO

from ..schema import resolved_by
from ..store.store import CHANGES_STATUSES, Store
from ..transform.spreadsheet import csv_cell
from .diff import finding_status
from .jobs import TIER_ORDER

COLUMNS = [
    "locator", "coverage", "asset_tier", "entity", "structural_path",
    "internal_label", "detectors", "first_seen_run_id", "last_seen_run_id",
    "finding_id", "status", "suppressed_by", "retention_exceeded",
]


def _over(asset: Any) -> str:
    """Retention rules the asset exceeds (retention_policy.py), "+"-joined."""
    from ..policy.retention_policy import exceeded

    return "+".join(exceeded((asset.asset_metadata or {}).get("retention", [])))

def write_csv(store: Store, source_id: str, out: TextIO,
              asset_ids: Collection[str] | None = None) -> int:
    """Write the report for one source, or for these of its assets only (web W134: one data
    object's Detailed Report). Returns the number of data rows."""
    writer = csv.writer(out)
    writer.writerow(COLUMNS)
    rows = 0
    by_asset: dict[str, list[Any]] = {}
    for item in store.findings_for_source(source_id):
        by_asset.setdefault(item.asset_id, []).append(item)

    unlisted = store.unlisted_asset_ids(source_id)
    for asset in store.assets_for_source(source_id):
        if asset_ids is not None and asset.id not in asset_ids:
            continue
        items = by_asset.get(asset.id, [])
        if not items:
            writer.writerow([csv_cell(v) for v in (
                asset.locator, asset.coverage, asset.tier, "", "", "", "", "", "",
                "", "asset_not_listed" if asset.id in unlisted else "", "", _over(asset),
            )])
            rows += 1
            continue
        for item in items:
            writer.writerow([csv_cell(v) for v in (
                asset.locator, asset.coverage, asset.tier, item.entity,
                item.structural_path, item.internal_label, "+".join(item.detectors),
                item.first_seen_run_id, item.last_seen_run_id,
                item.id, finding_status(item, asset, unlisted), item.suppressed_by,
                _over(asset),
            )])
            rows += 1
    return rows


# --- findings JSONL and summary (gap T48; engine plan R-OUT-1, R-OUT-3) -------------------


def _action(item: Any) -> str:
    """What was done about a finding. A scheduled scan reports and never changes a source:
    "reported", or "suppressed" when a reviewer marked it a false positive. Transformed copies
    and folder redaction print their own counts (sql_copy.py, folder.py)."""
    return "suppressed" if item.suppressed_by else "reported"


def finding_records(store: Store, source: str, source_id: str) -> Iterator[dict[str, Any]]:
    """One dict per finding of a source: the masked locator, data type, detectors, score
    (uncalibrated, null when none was kept), validation, status, action and the value's keyed
    hash (HMAC-SHA256 under the key ring's key_id, the store's fingerprint). Never a value."""
    assets = {asset.id: asset for asset in store.assets_for_source(source_id)}
    unlisted = store.unlisted_asset_ids(source_id)
    for item in store.findings_for_source(source_id):
        asset = assets[item.asset_id]
        yield {
            "source": source, "locator": asset.locator, "coverage": asset.coverage,
            "structural_path": item.structural_path, "label": item.entity,
            "internal_label": item.internal_label, "detectors": list(item.detectors),
            "score": item.score, "validation": item.validation,
            # gap T51a: a reviewer's false-positive mark is a person's decision
            "resolved_by": "human" if item.suppressed_by else resolved_by(item.validation),
            "status": finding_status(item, asset, unlisted), "action": _action(item),
            "value_hash": {"algorithm": "hmac-sha256", "key_id": item.key_id,
                           "digest": item.value_digest,
                           "normalization_version": item.normalization_version},
            "finding_id": item.id, "first_seen_run_id": item.first_seen_run_id,
            "last_seen_run_id": item.last_seen_run_id,
        }


def write_jsonl(store: Store, source: str, source_id: str, out: TextIO) -> int:
    """The findings report, one JSON object per line. Returns the number of lines."""
    import json

    count = 0
    for record in finding_records(store, source, source_id):
        out.write(json.dumps(record, sort_keys=True) + "\n")
        count += 1
    return count


def summary(store: Store, source: str, source_id: str) -> dict[str, Any]:
    """Counts by label, source, detector, action and status, with the assets' coverage.
    Zero findings is never "no personal data": coverage says what was read."""
    labels: Counter[str] = Counter()
    detectors: Counter[str] = Counter()
    actions: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    total = 0
    for record in finding_records(store, source, source_id):
        total += 1
        labels[record["label"]] += 1
        detectors.update(record["detectors"])
        actions[record["action"]] += 1
        statuses[record["status"]] += 1
    assets = store.assets_for_source(source_id)
    return {"findings": total, "by_source": {source: total}, "by_label": dict(sorted(labels.items())),
            "by_detector": dict(sorted(detectors.items())), "by_action": dict(sorted(actions.items())),
            "by_status": dict(sorted(statuses.items())), "assets": len(assets),
            "assets_by_coverage": dict(sorted(Counter(
                asset.coverage.split(":")[0] for asset in assets).items())),
            "coverage": coverage(store, source_id, assets)}


FULL_RUN_STATUSES = ("running", "paused", "completed", "partial", "failed", "stopped", "abandoned")
READ_CLASSES = ("complete", "sampled", "partial", "metadata_only", "failed")


def coverage(store: Store, source_id: str, assets: list[Any] | None = None) -> dict[str, Any]:
    """gap T140 (infra R24): what was listed and what was read, each with its own denominator.
    A table's columns are its data elements; files, collections and messages are objects, never
    added to them. Objects and tables are counted by how their latest read went (inventory's
    classes); records are a table's rows read of its total, a total the catalogue estimated
    counted as an estimate and a table with none counted unknown. The latest full run's listing
    (did it finish, and what its connector skipped, counts only) is apart from content coverage.
    Objects no longer listed are left out: their findings are what the last read found."""
    from ..api.inventory import columns_of, coverage_class

    assets = store.assets_for_source(source_id) if assets is None else assets
    unlisted = store.unlisted_asset_ids(source_id)
    objects = dict.fromkeys(("listed", *READ_CLASSES), 0)
    tables = dict.fromkeys(("listed", *READ_CLASSES), 0)
    elements = {"listed": 0, "read": 0}
    records = {"read": 0, "total": 0, "totals_estimated": 0, "totals_unknown": 0}
    for asset in assets:
        if asset.id in unlisted:
            continue
        meta = asset.asset_metadata or {}
        read_class = coverage_class(asset.coverage)
        columns = columns_of(meta, asset.coverage)
        counted = tables if columns else objects
        counted["listed"] += 1
        counted[read_class] += 1
        if not columns:
            continue
        elements["listed"] += columns["listed"]
        elements["read"] += columns["read"]
        rows_read, rows_total = meta.get("rows_read"), meta.get("rows_total")
        if isinstance(rows_read, int):
            records["read"] += rows_read
        if isinstance(rows_total, int):
            records["total"] += rows_total
            records["totals_estimated"] += bool(meta.get("rows_total_estimated"))
        else:
            records["totals_unknown"] += 1
    run = store.latest_run(source_id, FULL_RUN_STATUSES)
    listing = {"latest_full_run": None if run is None else run.status,
               "finished": run is not None and run.status in ("completed", "partial"),
               "connector": dict(((run.summary or {}).get("connector") or {}) if run else {})}
    return {"listing": listing, "objects": objects, "tables": tables, "data_elements": elements,
            "records": records}


SCAN_COLUMNS = [
    "section", "name", "coverage", "coverage_reason", "detected", "redacted",
    "not_redacted", "awaiting", "redaction", "redaction_reason",
]


# PRD R8
def write_scan_report(results: dict[str, Any], out: TextIO) -> int:
    """"Download Report" for an upload scan: the Scan Results numbers as CSV,
    from results.results() (live, or the saved copy once the files are
    deleted). One "total" row, one "data_type" row per type, one "file" row per
    file. Counts, masked file names and fixed codes only. Returns the rows."""
    writer = csv.writer(out)
    writer.writerow(SCAN_COLUMNS)

    def counts(item: dict[str, Any]) -> list[int]:
        return [item["detected"], item["redacted"], item["not_redacted"], item["awaiting"]]

    rows = [["total", "", "", "", *counts(results["totals"]), "", ""]]
    rows += [["data_type", item["entity"], "", "", *counts(item), "", ""]
             for item in results["by_type"]]
    for item in results["files"]:
        reasons = item["coverage_reasons"]
        rows.append([
            "file", item["name"], item["coverage"] or "not_scanned",
            reasons[0]["code"] if reasons else item["error_code"], *counts(item),
            item["outcome"], item["outcome_reason"],
        ])
    writer.writerows([csv_cell(value) for value in row] for row in rows)
    return len(rows)


# --- HTML inventory report (gap E3) ------------------------------------------------
# One static file: no scripts, no external assets. Every value from the store
# (locators and structural paths are attacker-chosen names) goes through _e.

_STYLE = """
body{font:14px/1.5 system-ui,sans-serif;margin:24px;color:#1a1a1a}
h1{font-size:22px}h2{font-size:16px;margin-top:28px}
table{border-collapse:collapse;width:100%}
th,td{border:1px solid #d0d0d0;padding:6px 8px;text-align:left;vertical-align:top;
overflow-wrap:anywhere}
th{background:#f2f2f2}
.banner{border:1px solid #b58900;background:#fff8e1;padding:10px 12px;margin:12px 0}
.note{color:#555}
dl{display:grid;grid-template-columns:max-content 1fr;gap:4px 16px}dt{color:#555}dd{margin:0}
"""


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _when(ms: int | None) -> str:
    if ms is None:
        return ""
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%d %H:%M UTC")


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    head = "".join(f"<th scope=\"col\">{_e(name)}</th>" for name in headers)
    body = "".join("<tr>" + "".join(f"<td>{_e(cell)}</td>" for cell in row) + "</tr>"
                   for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _coverage_rows(found: dict[str, Any]) -> list[tuple[str, Any]]:
    """gap T140: the HTML page's coverage lines, each with its denominator."""
    listing, objects, tables = found["listing"], found["objects"], found["tables"]
    elements, records = found["data_elements"], found["records"]
    state = listing["latest_full_run"]
    rows: list[tuple[str, Any]] = [
        ("Listing", "never run" if state is None else
         f"finished ({state})" if listing["finished"] else f"did not finish ({state})"),
        ("Objects read fully", f"{objects['complete']} of {objects['listed']}"),
    ]
    if tables["listed"]:
        estimated, unknown = records["totals_estimated"], records["totals_unknown"]
        rows += [
            ("Tables read fully", f"{tables['complete']} of {tables['listed']}"),
            ("Data elements (columns) read", f"{elements['read']} of {elements['listed']}"),
            ("Records (rows) read", f"{records['read']} of {records['total']}"
             + (f"; {estimated} of the tables' totals are estimates" if estimated else "")
             + (f"; {unknown} tables have no total" if unknown else "")),
        ]
    return rows


def write_html(store: Store, source_id: str, source: str, out: TextIO) -> int:
    """The inventory report for one source as a single HTML page. Leads with
    the state of the source (never scanned, latest run failed, assets not fully
    read), then counts, then every asset and finding. No detected values.
    Returns the number of asset and finding rows, as write_csv does."""
    assets = store.assets_for_source(source_id)
    findings = store.findings_for_source(source_id)
    unlisted = store.unlisted_asset_ids(source_id)
    latest = store.latest_run(source_id)
    listed = store.latest_run(source_id, ("completed", "partial"))
    by_asset: dict[str, list[Any]] = {}
    for item in findings:
        by_asset.setdefault(item.asset_id, []).append(item)

    banners = []
    if latest is None:
        banners.append("This source has not been scanned yet.")
    elif latest.status not in ("completed", "partial", *CHANGES_STATUSES):
        banners.append(f"The latest run did not finish ({latest.status}"
                       f"{': ' + latest.error_code if latest.error_code else ''}). "
                       "What follows is from earlier runs.")
    gaps = [asset for asset in assets if asset.coverage != "full"]
    if gaps:
        banners.append(f"{len(gaps)} of {len(assets)} assets were not fully read. Zero "
                       "findings on those assets is not evidence of no personal data.")
    over = [asset for asset in assets if _over(asset)]
    if over:
        banners.append(f"{len(over)} assets are older than a retention rule allows. These are "
                       "candidates for review, not deletion instructions.")
    if unlisted:
        banners.append(f"{len(unlisted)} assets are no longer listed by the source; their "
                       "findings are what the last read found.")

    tiers = {asset.tier for asset in assets}
    highest = next((tier for tier in TIER_ORDER if tier in tiers), "UNDETERMINED")
    new = sum(1 for item in findings if listed is not None
              and item.first_seen_run_id == listed.id)
    summary = [
        ("Source", source),
        ("Latest run", "never" if latest is None else f"{latest.status}, {_when(latest.started_ms)}"),
        ("Assets", len(assets)),
        ("Highest tier", highest if assets else "none"),
        ("Findings", len(findings)),
        ("New in the latest finished run", new),
        ("Assets not fully read", len(gaps)),
        *_coverage_rows(coverage(store, source_id, assets)),
        ("Over a retention rule", len(over)),
        ("Suppressed by a reviewer", sum(1 for item in findings if item.suppressed_by)),
    ]

    per_entity: Counter[str] = Counter()
    per_entity_assets: dict[str, set[Any]] = {}
    for item in findings:
        per_entity[item.entity] += 1
        per_entity_assets.setdefault(item.entity, set()).add(item.asset_id)

    rows = []
    for asset in assets:
        items = by_asset.get(asset.id, [])
        if not items:
            rows.append([asset.locator, asset.coverage, asset.tier, "", "", "", "",
                         "asset_not_listed" if asset.id in unlisted else "", "", _over(asset)])
        rows += [[asset.locator, asset.coverage, asset.tier, item.entity, item.structural_path,
                  item.internal_label, "+".join(item.detectors),
                  finding_status(item, asset, unlisted), item.suppressed_by, _over(asset)]
                 for item in items]

    parts = [
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">",
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; "
        "style-src 'unsafe-inline'\">",
        f"<title>Personal data inventory: {_e(source)}</title><style>{_STYLE}</style></head><body>",
        f"<h1>Personal data inventory: {_e(source)}</h1>",
        f"<p class=\"note\">Generated {_e(_when(store.clock()))}. Findings are candidates "
        "from automated detection, which can miss values. This is not a compliance "
        "statement. No detected values are stored or shown.</p>",
        *(f"<p class=\"banner\" role=\"status\">{_e(text)}</p>" for text in banners),
        "<dl>", *(f"<dt>{_e(name)}</dt><dd>{_e(value)}</dd>" for name, value in summary), "</dl>",
    ]
    if per_entity:
        parts += ["<h2>By data type</h2>", _table(
            ["Data type", "Findings", "Assets"],
            [[entity, count, len(per_entity_assets[entity])]
             for entity, count in sorted(per_entity.items())])]
    if assets:
        parts += ["<h2>Assets and findings</h2>", _table(
            ["Asset", "Coverage", "Tier", "Data type", "Where", "Label", "Detectors",
             "Status", "Suppressed by", "Over retention"], rows)]
    else:
        parts.append("<p>0 assets.</p>")
    parts.append("</body></html>\n")
    out.write("".join(parts))
    return len(rows)
