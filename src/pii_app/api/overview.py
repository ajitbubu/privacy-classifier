"""The Overview page's figures in one read (web W26, PRD V4).

Two kinds of count are kept apart and labelled (web K15):

- uploads count *items*: occurrences in uploaded files, each with one outcome
  (redacted, not redacted or awaiting; transform/results.py);
- scheduled sources count *values*: one per value and location in a source's
  latest read (store.scheduled_sources), which a scan never redacts in place.

A number of one kind is never added to a number of the other. Only counts,
names and fixed codes are returned; no value, masked or otherwise.

web W120: an organization or department narrows every source figure to the sources of the
applications that name it; uploads belong to no application, so they are left out then (scope
says so). by_application compares the applications' sources, and those in none.
"""

from collections import Counter
from typing import Any

from ..policy.catalog import (
    CATEGORIES,
    CUSTOM_CATEGORY,
    DATA_TYPES,
    PACK_LABELS,
    PACK_REGIONS,
    pack_entities,
)
from ..policy.policy import FRAMEWORKS, classify
from ..store.store import Store, StoreError
from ..transform.results import results

WEEK_MS = 7 * 24 * 3600 * 1000
IN_FLIGHT = ("queued", "running", "pausing", "stopping", "paused")
MAX_SCANS = 500     # newest upload scans counted; "truncated" says when older ones were left out
MAX_HOTSPOTS = 5
MAX_ACTIVE = 4
RISK = {"RESTRICTED": "high", "CONFIDENTIAL": "medium"}  # web K16; anything else: low
RANK = {"high": 0, "medium": 1, "low": 2}


def category_of(entity: str) -> str:
    return DATA_TYPES[entity][0] if entity in DATA_TYPES else CUSTOM_CATEGORY[0]


def _risk(tiers: set[str]) -> str:
    return min((RISK.get(t, "low") for t in tiers), key=RANK.__getitem__, default="low")


def _top(counts: Counter[str]) -> str | None:
    return max(counts, key=lambda c: (counts[c], c)) if counts else None


# web W26 (PRD V4): one aggregate endpoint replacing the mock
def overview(store: Store, now_ms: int, weeks: int,
             max_hotspots: int | None = MAX_HOTSPOTS, organization: str | None = None,
             department: str | None = None, policy_path: str | None = None) -> dict[str, Any]:
    from .dashboard import DERIVED_HOSTING, estate, shape_of_file  # inventory imports this module

    # web W120: the applications in scope, and each source's application
    apps = {a["id"]: a for a in store.applications()}
    held_by = {name: c["application_id"] for name, c in store.source_contexts().items()
               if c["application_id"] in apps}
    scoped = organization is not None or department is not None
    in_scope = {i for i, a in apps.items()
                if (organization is None or a["organization"] == organization)
                and (department is None or a["department"] == department)}

    packs = {fw: set(pack_entities(fw)) for fw in PACK_LABELS if fw in FRAMEWORKS}
    week_start = now_ms - weeks * WEEK_MS
    found_by_week, redacted_by_week = [0] * weeks, [0] * weeks

    def week_of(ms: int | None) -> int | None:
        if ms is None or ms < week_start or ms > now_ms:
            return None
        return min(weeks - 1, (ms - week_start) // WEEK_MS)

    category_ids = [c for c, _ in CATEGORIES] + [CUSTOM_CATEGORY[0]]
    categories = {c: {"found": 0, "redacted": 0, "source_values": 0} for c in category_ids}
    regulations = {fw: {"found": 0, "redacted": 0, "upload_scans": 0, "sources": 0}
                   for fw in packs}
    totals = {"found": 0, "redacted": 0, "not_redacted": 0, "awaiting": 0, "files": 0}
    awaiting_scans: list[dict[str, Any]] = []
    failed_scans: list[dict[str, Any]] = []
    secrets = {"items": 0, "values": 0}
    hotspots: list[dict[str, Any]] = []
    active: list[dict[str, Any]] = []
    upload_shapes: Counter[str] = Counter()  # web W111: the counted scans' files
    upload_reads: Counter[str] = Counter()

    last_scan_ms: int | None = None  # web W117: the newest finished scan or source read
    scans = [] if scoped else store.list_scans(limit=MAX_SCANS + 1)  # web W120: no uploads
    truncated = len(scans) > MAX_SCANS
    scans = scans[:MAX_SCANS]
    progress = store.scan_progress([s["id"] for s in scans])
    for scan in scans:
        counts = progress.get(scan["id"], {})
        if scan["state"] in IN_FLIGHT:  # web W98: the scan page's percent
            active.append({"kind": "upload", "id": scan["id"], "name": scan["name"], "state": scan["state"],
                           "files_finished": counts.get("files_finished", 0),
                           "files_total": scan["files_total"], "percent": counts.get("percent", 0)})
        if scan["state"] == "failed":
            failed_scans.append({"id": scan["id"], "name": scan["name"]})
        if scan["state"] == "draft":
            continue
        if scan["finished_ms"]:
            last_scan_ms = max(last_scan_ms or 0, scan["finished_ms"])
        try:
            view = results(store, scan["id"])
        except StoreError:  # deleted between the list and this read
            continue
        totals["files"] += view["coverage"]["scanned"] + view["coverage"]["partial"]
        for f in view["files"]:
            upload_shapes[shape_of_file(f.get("extension") or f["name"])] += 1
            upload_reads[f["coverage"] or "not_scanned"] += 1
        for key, total_key in (("detected", "found"), ("redacted", "redacted"),
                               ("not_redacted", "not_redacted"), ("awaiting", "awaiting")):
            totals[total_key] += view["totals"][key]
        week = week_of(scan["finished_ms"] or scan["started_ms"])
        if week is not None:
            found_by_week[week] += view["totals"]["detected"]
        run = view["run"]
        week = week_of(run["finished_ms"]) if run else None
        if week is not None:
            redacted_by_week[week] += view["totals"]["redacted"]
        if scan["state"] == "completed" and view["totals"]["awaiting"]:
            awaiting_scans.append({"id": scan["id"], "name": scan["name"],
                                   "count": view["totals"]["awaiting"]})
        open_by_category: Counter[str] = Counter()
        tiers: set[str] = set()
        in_pack: set[str] = set()
        for row in view["by_type"]:
            entity, found, redacted = row["entity"], row["detected"], row["redacted"]
            bucket = categories[category_of(entity)]
            bucket["found"] += found
            bucket["redacted"] += redacted
            if entity == "SECRET":
                secrets["items"] += found - redacted
            for fw, members in packs.items():
                if entity in members:
                    regulations[fw]["found"] += found
                    regulations[fw]["redacted"] += redacted
                    in_pack.add(fw)
            if found > redacted:
                open_by_category[category_of(entity)] += found - redacted
                tiers.add(classify(entity)[0])
        for fw in in_pack:
            regulations[fw]["upload_scans"] += 1
        if open_by_category:
            hotspots.append({"kind": "upload", "id": scan["id"], "name": scan["name"],
                             "source_kind": "upload", "unit": "items",
                             "unredacted": sum(open_by_category.values()),
                             "top_category": _top(open_by_category), "risk": _risk(tiers)})

    sources = store.scheduled_sources()
    if scoped:
        sources = [s for s in sources if held_by.get(s["name"]) in in_scope]
    # web W129 (08a's Connected Sources): where the sources are hosted, as the Data Ecosystem
    # says it (an admin's value, else one the connector makes certain, else not set)
    contexts = store.source_contexts()
    hosting: Counter[str] = Counter(
        (contexts.get(s["name"], {}).get("hosting") or DERIVED_HOSTING.get(s["kind"]) or "not_set")
        for s in sources)
    new_by_week = [0] * weeks  # web W129: standing source values by the week first found
    by_app: dict[str | None, dict[str, Any]] = {}
    failing = []
    source_values = 0
    source_assets = 0
    for source in sources:
        source_assets += source["assets_scanned"]
        run = source["latest_run"]
        if run and run["finished_ms"]:
            last_scan_ms = max(last_scan_ms or 0, run["finished_ms"])
        if run and run["status"] == "failed":
            failing.append({"id": source["id"], "name": source["name"],
                            "error_code": run["error_code"]})
        by_category: Counter[str] = Counter()
        tiers = set()
        in_pack = set()
        for row in source["findings"]:
            category = category_of(row["entity"])
            by_category[category] += row["count"]
            categories[category]["source_values"] += row["count"]
            tiers.add(row["tier"])
            if row["entity"] == "SECRET":
                secrets["values"] += row["count"]
            in_pack |= {fw for fw, members in packs.items() if row["entity"] in members}
        for fw in in_pack:
            regulations[fw]["sources"] += 1
        for first in source["first_seen"]:
            week = week_of(first["ms"])
            if week is not None:
                new_by_week[week] += first["count"]
        values = sum(by_category.values())
        source_values += values
        row = by_app.setdefault(held_by.get(source["name"]),
                                {"sources": 0, "categories": Counter(), "tiers": set()})
        row["sources"] += 1
        row["categories"].update(by_category)
        row["tiers"] |= tiers
        if values:
            hotspots.append({"kind": "source", "id": source["id"], "name": source["name"],
                             "source_kind": source["kind"], "unit": "values",
                             "unredacted": values, "top_category": _top(by_category),
                             "risk": _risk(tiers)})

    attention: list[dict[str, Any]] = []
    if awaiting_scans:
        first = max(awaiting_scans, key=lambda s: s["count"])
        attention.append({"kind": "awaiting_review", "tone": "warning",
                          "count": sum(s["count"] for s in awaiting_scans),
                          "scans": len(awaiting_scans), "scan_id": first["id"],
                          "scan_name": first["name"]})
    for source in failing:
        attention.append({"kind": "source_failed", "tone": "destructive",
                          "source_id": source["id"], "source_name": source["name"],
                          "error_code": source["error_code"]})
    for scan in failed_scans[:3]:
        attention.append({"kind": "scan_failed", "tone": "destructive",
                          "scan_id": scan["id"], "scan_name": scan["name"]})
    if secrets["items"] or secrets["values"]:
        attention.append({"kind": "secrets", "tone": "warning", **secrets})
    # web W117 (08a): a source nobody answers for, as the Data Ecosystem counts it (web W115)
    owners = store.source_owners()
    unowned = sorted(s["name"] for s in sources if s["name"] not in owners)
    if unowned:
        attention.append({"kind": "no_owner", "tone": "warning", "count": len(unowned),
                          "source_name": unowned[0]})

    # web W129 (08a's "confirmed elements not tagged"): an element's tag is the policy file's
    # action (web W121), so with no file, or one that can't be used, no element has a tag
    if source_values:
        from .elements import policy_state  # elements imports this module

        state, _ = policy_state(policy_path)
        if state["status"] != "set":
            attention.append({"kind": "policy_not_set", "tone": "warning", **state})

    hotspots.sort(key=lambda h: (RANK[h["risk"]], -h["unredacted"], h["name"]))
    active.extend(a for a in _active_sources(store, now_ms)
                  if not scoped or any(s["name"] == a["name"] for s in sources))
    return {
        "generated_ms": now_ms,
        "last_scan_ms": last_scan_ms,
        "weeks": [{"start_ms": week_start + i * WEEK_MS, "found": found_by_week[i],
                   "redacted": redacted_by_week[i]} for i in range(weeks)],
        "uploads": totals,
        "sources": {"connected": len(sources), "failing": len(failing),
                    "assets_scanned": source_assets, "values": source_values,
                    # web W129: applications holding a connected source; sources by hosting
                    "applications": len({held_by[s["name"]] for s in sources if s["name"] in held_by}),
                    "hosting": {h: hosting[h] for h in ("on_prem", "cloud", "this_computer", "not_set")},
                    "new_by_week": new_by_week},
        "categories": [{"id": c, **categories[c]} for c in category_ids
                       if c != CUSTOM_CATEGORY[0] or any(categories[c].values())],
        # web W83: where each pack's law is from, as the canvas's Policies in Use names it
        "regulations": [{"id": fw, "label": PACK_LABELS[fw], "region": PACK_REGIONS.get(fw), **regulations[fw]}
                        for fw in packs],
        "hotspots": hotspots[:max_hotspots],
        "active_scans": {"count": len(active), "scans": active[:MAX_ACTIVE]},
        "attention": attention,
        "truncated": truncated,
        "scope": None if not scoped else {"organization": organization, "department": department,
                                          "applications": len(in_scope), "sources": len(sources)},
        "by_application": _by_application(by_app, apps),
        **estate(store, sources, upload_shapes, upload_reads),  # web W111
    }


def _by_application(by_app: dict[str | None, dict[str, Any]],
                    apps: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """web W120: each application with a connected source in scope, then the sources in none
    (id None): their values by category (most first), the top one and the risk. Values found
    in a source's latest read; a scan never redacts a source in place."""
    out = []
    for app_id, row in by_app.items():
        app = apps.get(app_id or "")
        cats: Counter[str] = row["categories"]
        out.append({"id": app_id, "name": app["name"] if app else None,
                    "organization": app["organization"] if app else None,
                    "department": app["department"] if app else None,
                    "sources": row["sources"], "values": sum(cats.values()),
                    "categories": [{"id": c, "count": cats[c]}
                                   for c in sorted(cats, key=lambda c: (-cats[c], c)) if cats[c]],
                    "top_category": _top(+cats), "risk": _risk(row["tiers"]) if +cats else None})
    out.sort(key=lambda r: (r["id"] is None, -r["values"], r["name"] or ""))
    return out


def _active_sources(store: Store, now_ms: int) -> list[dict[str, Any]]:
    """web W100 (the canvas's 00a Active Scans): a connected source being scanned, paused or
    waiting for the worker is an active scan too. Its progress is its assets read of those
    listed (never 100 until the run ends). Names and kinds only, no locator."""
    live, _ = store.source_runs(now_ms + 1)  # started after now: only those still going
    out: list[dict[str, Any]] = []
    for run in live:
        if run["status"] not in ("running", "paused", "resumed"):
            continue
        total, done = run["assets_total"] or 0, run["assets_done"] or 0
        state = ("paused" if run["status"] == "paused" else "queued" if run["status"] == "resumed"
                 else {"pause": "pausing", "stop": "stopping"}.get(run["control"] or "", "running"))
        out.append({"kind": "source", "id": run["id"], "name": run["source"], "source_kind": run["kind"],
                    "state": state, "files_finished": done, "files_total": total,
                    "percent": min(done * 100 // total, 99) if total else 0})
    going = {run["name"] for run in out}
    for queued in store.queued_sources():
        if queued["source"] not in going:
            out.append({"kind": "source", "id": f"queued:{queued['source']}", "name": queued["source"],
                        "source_kind": queued["kind"], "state": "queued", "files_finished": 0,
                        "files_total": 0, "percent": 0})
    return out
