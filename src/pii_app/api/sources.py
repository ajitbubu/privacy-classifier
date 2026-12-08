"""Scheduled sources as the Scans and Sources pages show them (web W22): each source a scan
job owns, its schedule, its latest run, how much it has read and the values it holds.

Read-only. The job files stay the source of truth for what a job scans and when; a schedule
is read from the job the latest run used, and only its timing fields (store.SCHEDULE_FIELDS),
never a path, host or secret-file name. web W23: a source a job file defines is listed with
the schedule its scheduler recorded (before any run too), marked as from a job file; Scan Now
is offered for it while that scheduler is running. A source saved in the UI says whether its
schedule is on.
"""

from collections import Counter
from typing import Any

from ..policy.catalog import PACK_LABELS, pack_entities
from ..policy.policy import FRAMEWORKS
from ..store.store import Store, scheduled_due_ms
from .overview import _risk, _top, category_of

MINUTE_MS = 60_000
# web W23: a scheduler looks at least every minute (scheduler.MAX_WAIT_SECONDS) unless a run is
# going; one not seen for this long is taken as not running, so Scan Now would wait for nothing.
SCHEDULER_SEEN_MS = 15 * MINUTE_MS


def scheduler_running(job_source: dict[str, Any] | None, now_ms: int) -> bool:
    return job_source is not None and now_ms - int(job_source["seen_ms"]) <= SCHEDULER_SEEN_MS


def list_sources(store: Store) -> dict[str, Any]:
    packs = {fw: set(pack_entities(fw)) for fw in PACK_LABELS if fw in FRAMEWORKS}
    views = []
    saved = {row["name"]: row for row in store.saved_sources()}  # gap T59, web W24
    jobs = store.job_file_sources()  # web W23
    now = store.clock()
    for source in store.scheduled_sources():
        run = source["latest_run"]
        this_saved = (saved.get(source["name"]) or {}).get("kind") == source["kind"]
        job = jobs.get(source["name"]) if not this_saved else None
        # web W23: a job file's schedule as its scheduler last read it, else the latest run's
        schedule = (job or {}).get("schedule") or (run or {}).get("schedule") or {}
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
                       else "partial" if run["status"] in ("partial", "changes_partial")
                       else "ok"),
            "latest_run": None if run is None else {
                key: run[key] for key in ("status", "error_code", "started_ms", "finished_ms", "kind")},
            # This is the latest explicit Test Connection probe, not a live health assertion.
            "latest_test": source["latest_test"],
            "last_completed_ms": source["last_completed_ms"],
            "schedule": {"interval_minutes": (saved[source["name"]]["interval_minutes"]
                                              if this_saved else interval),
                         "hint": schedule.get("schedule_hint"),
                         "watch": bool(schedule.get("watch")),
                         "full_rescan_every": schedule.get("full_rescan_every"),
                         # web W93: a saved source's dated schedule (jobs/schedule.py)
                         "at": saved[source["name"]].get("schedule") if this_saved else None},
            # Only a job run by `serve` repeats; `run` once from cron or by hand has no next.
            # web W93: a saved source's from its schedule (as the worker reckons it)
            "next_run_ms": (scheduled_due_ms(saved[source["name"]],
                                             run["started_ms"] if run is not None else None)
                            if this_saved
                            else run["started_ms"] + interval * MINUTE_MS
                            if run is not None and interval else None),
            # web W23: defined in a job file, listed read-only; Scan Now while its scheduler runs
            "job_file": job is not None,
            "scheduler_running": scheduler_running(job, now),
            "assets_scanned": source["assets_scanned"],
            "values": values,
            "top_category": _top(by_category),
            "risk": _risk(tiers) if values else None,
            "packs": [PACK_LABELS[fw] for fw, members in packs.items() if members & entities],
            # gap T59: chosen in the web UI (Scan now applies); its path is an admin's read
            "folder_source": (source["kind"] == "fs"
                              and (saved.get(source["name"]) or {}).get("kind") == "fs"),
            # web W24: added in the web UI (Scan Now and its settings apply); any kind
            "saved_source": this_saved,
            "scan_requested": ((this_saved and saved[source["name"]]["requested_ms"] is not None)
                               or (job is not None and job["requested_ms"] is not None)),
            # web W23: the on/off switch; a job file's schedule is the file's
            "schedule_on": (saved[source["name"]]["schedule_off_ms"] is None if this_saved
                            else None),
        })
    return {"sources": views}
