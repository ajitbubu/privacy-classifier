"""Scheduled sources as the Scans and Sources pages show them (web W22): each source a scan
job owns, its schedule, its latest run, how much it has read and the values it holds.

Read-only. The job files stay the source of truth for what a job scans and when (the source
registry is web W23); a schedule is read from the job the latest run used, and only its
timing fields (store.SCHEDULE_FIELDS), never a path, host or secret-file name.
"""

from collections import Counter
from typing import Any

from ..policy.catalog import PACK_LABELS, pack_entities
from ..policy.policy import FRAMEWORKS
from ..store.store import Store
from .overview import _risk, _top, category_of

MINUTE_MS = 60_000


def list_sources(store: Store) -> dict[str, Any]:
    packs = {fw: set(pack_entities(fw)) for fw in PACK_LABELS if fw in FRAMEWORKS}
    views = []
    saved = {row["name"]: row for row in store.saved_sources()}  # gap T59, web W24
    for source in store.scheduled_sources():
        run = source["latest_run"]
        schedule = (run or {}).get("schedule") or {}
        interval = schedule.get("interval_minutes")
        by_category: Counter[str] = Counter()
        tiers: set[str] = set()
        entities: set[str] = set()
        for row in source["findings"]:
            by_category[category_of(row["entity"])] += row["count"]
            tiers.add(row["tier"])
            entities.add(row["entity"])
        values = sum(by_category.values())
        views.append({
            "id": source["id"], "name": source["name"], "kind": source["kind"],
            "created_ms": source["created_ms"],
            "status": ("never_run" if run is None else "failing" if run["status"] == "failed"
                       else "ok"),
            "latest_run": None if run is None else {
                key: run[key] for key in ("status", "error_code", "started_ms", "finished_ms", "kind")},
            "schedule": {"interval_minutes": interval, "hint": schedule.get("schedule_hint"),
                         "watch": bool(schedule.get("watch")),
                         "full_rescan_every": schedule.get("full_rescan_every")},
            # Only a job run by `serve` repeats; `run` once from cron or by hand has no next.
            "next_run_ms": (run["started_ms"] + interval * MINUTE_MS
                            if run is not None and interval else None),
            "assets_scanned": source["assets_scanned"],
            "values": values,
            "top_category": _top(by_category),
            "risk": _risk(tiers) if values else None,
            "packs": [PACK_LABELS[fw] for fw, members in packs.items() if members & entities],
            # gap T59: chosen in the web UI (Scan now applies); its path is an admin's read
            "folder_source": (source["kind"] == "fs"
                              and (saved.get(source["name"]) or {}).get("kind") == "fs"),
            # web W24: added in the web UI (Scan Now and its settings apply); any kind
            "saved_source": (saved.get(source["name"]) or {}).get("kind") == source["kind"],
            "scan_requested": ((saved.get(source["name"]) or {}).get("kind") == source["kind"]
                               and saved[source["name"]]["requested_ms"] is not None),
        })
    return {"sources": views}
