"""The Redaction page (web W28): redaction jobs across upload scans, what waits for approval,
and how each category was masked, from each scan's results (transform/results.py).

Counts are upload items (web K15; sources are never redacted in place). A job's files are
checked after writing: a copy in which a value is still found is not kept, and the file
counts as not redacted with its reason. Nothing here calls a file or job "clean" or "safe":
a check finds no value it was looking for, which is all it says.
"""

from collections import Counter
from typing import Any

from ..policy.catalog import PACK_LABELS, pack_entities
from ..policy.policy import FRAMEWORKS
from ..store.store import Store, StoreError
from ..transform.results import results
from .overview import category_of

MAX_SCANS = 500
MAX_JOBS = 50


# web W28: redaction jobs across scans
def redaction_overview(store: Store) -> dict[str, Any]:
    packs = {fw: set(pack_entities(fw)) for fw in PACK_LABELS if fw in FRAMEWORKS}
    totals = {"redacted": 0, "awaiting": 0, "files_written": 0, "files_not_redacted": 0}
    styles: dict[str, Counter[str]] = {}
    waiting: dict[str, dict[str, Any]] = {}
    jobs: list[dict[str, Any]] = []
    for scan in store.list_scans(limit=MAX_SCANS):
        if scan["state"] in ("draft", "queued", "running", "pausing", "stopping"):
            continue
        try:
            view = results(store, scan["id"])
        except StoreError:
            continue
        totals["redacted"] += view["totals"]["redacted"]
        totals["awaiting"] += view["totals"]["awaiting"]
        for item in view["redaction_log"]:
            if item["result"] == "redacted" and item["style"]:
                styles.setdefault(category_of(item["entity"]), Counter())[item["style"]] += item["count"]
        for t in view["by_type"]:
            if not t["awaiting"]:
                continue
            group = waiting.setdefault(category_of(t["entity"]), {
                "count": 0, "packs": set(), "oldest_ms": None, "scans": {}})
            group["count"] += t["awaiting"]
            group["packs"] |= {PACK_LABELS[fw] for fw, members in packs.items() if t["entity"] in members}
            when = scan["finished_ms"] or scan["created_ms"]
            group["oldest_ms"] = when if group["oldest_ms"] is None else min(group["oldest_ms"], when)
            group["scans"][scan["id"]] = group["scans"].get(scan["id"], 0) + t["awaiting"]
        run = view["run"]
        if run is None:
            continue
        outcomes = Counter(f["outcome"] for f in view["files"])
        written = outcomes.get("verified", 0)
        not_redacted = sum(n for o, n in outcomes.items() if o in ("not_redacted", "failed"))
        totals["files_written"] += written
        totals["files_not_redacted"] += not_redacted
        reasons = Counter(f["outcome_reason"] for f in view["files"]
                          if f["outcome"] in ("not_redacted", "failed") and f["outcome_reason"])
        jobs.append({
            "scan_id": scan["id"], "scan_name": scan["name"], "run_id": run["id"],
            "state": run["state"], "approved_by": run["approved_by"],
            "approved_ms": run["approved_ms"], "finished_ms": run["finished_ms"],
            "items_redacted": view["totals"]["redacted"], "files_total": run["files_total"],
            "files_done": run["files_done"], "files_written": written,
            "files_not_redacted": not_redacted,
            "reasons": [{"reason": r, "files": n} for r, n in reasons.most_common()],
            "downloadable": any(f["downloadable"] for f in view["files"]),
            "files_state": view["files_state"],
        })
    jobs.sort(key=lambda j: -(j["finished_ms"] or j["approved_ms"] or 0))
    return {
        "totals": totals,
        "styles": [{"category": c, "style": counts.most_common(1)[0][0],
                    "items": sum(counts.values()),
                    "by_style": [{"style": s, "items": n} for s, n in counts.most_common()]}
                   for c, counts in sorted(styles.items())],
        "waiting": sorted(({"category": c, "count": g["count"], "packs": [label for label in PACK_LABELS.values() if label in g["packs"]],
                            "oldest_ms": g["oldest_ms"], "scans": len(g["scans"]),
                            "scan_id": max(g["scans"], key=g["scans"].__getitem__)}
                           for c, g in waiting.items()), key=lambda g: -g["count"]),
        "jobs": jobs[:MAX_JOBS],
    }
