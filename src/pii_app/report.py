"""Inventory report: one row per finding, plus one row per asset without
findings. Locators are already masked; detected values are never stored, so
they cannot appear here. Coverage is always shown: zero findings on an asset
that was not fully read is not evidence of no personal data.
"""

import csv
from typing import TextIO

from .store import Store

COLUMNS = [
    "locator", "coverage", "asset_tier", "entity", "structural_path",
    "internal_label", "detectors", "first_seen_run_id", "last_seen_run_id",
]

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _cell(value) -> str:
    """Neutralize spreadsheet formula injection from attacker-chosen names."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(_FORMULA_PREFIXES) else text


def write_csv(store: Store, source_id: str, out: TextIO) -> int:
    """Write the report for one source. Returns the number of data rows."""
    writer = csv.writer(out)
    writer.writerow(COLUMNS)
    rows = 0
    by_asset: dict[str, list] = {}
    for item in store.findings_for_source(source_id):
        by_asset.setdefault(item.asset_id, []).append(item)

    for asset in store.assets_for_source(source_id):
        items = by_asset.get(asset.id, [])
        if not items:
            writer.writerow([_cell(v) for v in (
                asset.locator, asset.coverage, asset.tier, "", "", "", "", "", "",
            )])
            rows += 1
            continue
        for item in items:
            writer.writerow([_cell(v) for v in (
                asset.locator, asset.coverage, asset.tier, item.entity,
                item.structural_path, item.internal_label, "+".join(item.detectors),
                item.first_seen_run_id, item.last_seen_run_id,
            )])
            rows += 1
    return rows
