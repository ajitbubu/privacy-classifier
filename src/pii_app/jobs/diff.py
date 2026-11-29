"""What changed between runs, read from the store (gap A3, A4, E5).

A finding's identity is (asset, structural_path, entity, normalization version,
value digest): keys.finding_identity. The store keeps one row per identity with
the runs that first and last saw it, so nothing here compares two result sets.

Finding status in the report:

  asset_not_listed  the source no longer lists the asset (deleted, moved or
                    excluded); its findings are what the last read found
  unverified        the asset's latest read failed or was not a full read; its
                    earlier findings are carried forward, never called gone
  not_detected      a later full read of the asset did not find it (the value
                    was removed, or the detectors or policy changed)
  current           found by the asset's latest full read

Suppressions (a reviewer's "false positive" mark) are applied when an alert is
composed, immediately before it is sent, not when it is queued: a finding
suppressed while its alert waited is left out. A suppression that arrives
after the alert left is not recalled.
"""

from collections import Counter
from dataclasses import replace
from typing import Any

from ..store.store import COMPLETE_COVERAGES, ClaimedEvent, Store

MAX_ALERT_ASSETS = 200


def complete_read(coverage: str) -> bool:
    """Every value that could hold a finding was read. A table whose binary
    columns were skipped counts: findings come from its text columns, all read."""
    return coverage in COMPLETE_COVERAGES  # web W62: one tuple, also used in SQL (store.py)


def finding_status(finding: Any, asset: Any, unlisted: set[str]) -> str:
    if asset.id in unlisted:
        return "asset_not_listed"
    if not complete_read(asset.coverage):
        return "unverified"
    if finding.last_seen_run_id != asset.last_scanned_run_id:
        return "not_detected"
    return "current"


def compose_alert(store: Store, event: ClaimedEvent) -> ClaimedEvent | None:
    """The event as it should be sent now. A new_findings event is rebuilt from
    the store without suppressed findings; None when none are left. Other
    events are sent as queued."""
    if event.kind != "new_findings":
        return event
    rows = store.new_findings(event.payload["run_id"])
    if not rows:
        return None
    by_entity: Counter[str] = Counter()
    by_tier: Counter[str] = Counter()
    assets: dict[Any, Any] = {}
    for row in rows:
        by_entity[row.entity] += row.count
        by_tier[row.internal_label] += row.count
        assets[row.asset_id] = row.locator
    payload = {
        "run_id": event.payload["run_id"],
        "new_findings": sum(by_entity.values()),
        "by_entity": dict(by_entity),
        "by_tier": dict(by_tier),
        "asset_ids": list(assets)[:MAX_ALERT_ASSETS],
    }
    if "locators" in event.payload:  # the job set include_paths
        payload["locators"] = list(assets.values())[:MAX_ALERT_ASSETS]
    return replace(event, payload=payload)
