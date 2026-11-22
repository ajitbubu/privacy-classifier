"""Scan Results numbers (ui design 1A, 1C, 2A; ui eng D24-D26): the
ResultsAggregator of the eng plan (ui eng D3).

Every current finding has exactly one outcome, so detected = redacted + not
redacted + awaiting holds for the totals, each data type and each file:

  awaiting      no approval covers it yet (none made, made before a re-scan
                found it, or its file is still being redacted)
  redacted      approved Redact, and its file's redacted copy was verified
  not_redacted  approved Keep ("kept_by_reviewer", or "kept_needs_review" when
                it was kept only because the finding needs review), or approved
                Redact in a file that could not be redacted (the file's reason code)

redaction_log ("What Was Redacted") lists the decided findings per file and
data type: how many were redacted and in which style, and how many were not,
with the reason code. A reviewer's Keep reason (free text) is not included.

Only counts, ids and fixed codes; no values, masked or otherwise.
"""

from collections import Counter
from typing import Any

from ..store.store import Store, StoreError

PENDING = {"queued", "running"}


def outcome_of(run: dict[str, Any] | None, scan_file_id: str, decision: str | None,
               for_review: int) -> tuple[str, str | None]:
    """One current finding's outcome and reason code, given the scan's current redaction run
    (store.current_run) and the decision that run's approval made for it (None: not covered).
    Shared by Scan Results and Findings (web W25)."""
    if run is None or decision is None:  # no approval covers it
        return "awaiting", None
    file = run["files"].get(scan_file_id)
    if file is None or file["status"] in PENDING:
        return "awaiting", None
    if decision == "keep":
        # gap T33: kept because nobody confirmed it, not because a reviewer chose to.
        return "not_redacted", "kept_needs_review" if for_review else "kept_by_reviewer"
    if file["status"] == "verified":
        return "redacted", None
    return "not_redacted", file["reason_code"] or file["status"]


# PRD R1, R3, R4, R5, R6, X10: results counts
def summarize(store: Store, scan_id: str) -> dict[str, Any]:
    scan = store.get_scan(scan_id)
    if scan is None:  # callers look the scan up first
        raise StoreError("scan_not_found")
    files = store.list_scan_files(scan_id)
    # Counted in the database: a large scan has far more findings than groups.
    run = store.current_run(scan_id)
    groups = store.outcome_counts(scan_id, run["approval_id"] if run else None)

    def outcome(scan_file_id: str, decision: str | None,
                for_review: int) -> tuple[str, str | None]:
        return outcome_of(run, scan_file_id, decision, for_review)

    def empty() -> dict[str, Any]:
        return {"detected": 0, "redacted": 0, "not_redacted": 0, "awaiting": 0}

    totals, by_file = empty(), {f["id"]: empty() for f in files}
    by_type: dict[str, dict[str, int]] = {}
    reasons: Counter[str] = Counter()
    log: Counter[tuple[Any, ...]] = Counter()
    for scan_file_id, entity, decision, style, for_review, count in groups:
        result, reason = outcome(scan_file_id, decision, for_review)
        if result != "awaiting":
            log[(scan_file_id, entity, result, style if result == "redacted" else None,
                 reason)] += count
        for bucket in (totals, by_type.setdefault(entity, empty()), by_file[scan_file_id]):
            bucket["detected"] += count
            bucket[result] += count
        if reason:
            reasons[reason] += count

    coverage = Counter(f["coverage"] or "not_scanned" for f in files if f["stage"] != "queued")
    run_view = None
    if run is not None:
        done = sum(1 for f in run["files"].values() if f["status"] not in PENDING)
        run_view = {"id": run["id"], "state": run["state"], "approved_by": run["approved_by"],
                    "approved_ms": run["approved_ms"], "finished_ms": run["finished_ms"],
                    "files_done": done, "files_total": len(run["files"])}
    order = {f["id"]: index for index, f in enumerate(files)}
    redaction_log = [
        {"file_id": file_id, "entity": entity, "result": result, "style": style,
         "reason": reason, "count": count}
        for (file_id, entity, result, style, reason), count in sorted(
            log.items(), key=lambda kv: (order[kv[0][0]], kv[0][1], kv[0][2], kv[0][3] or ""))
    ]
    file_views = []
    for f in files:
        rf = (run or {}).get("files", {}).get(f["id"])
        file_views.append({
            "file_id": f["id"], "name": f["display_name"], "coverage": f["coverage"],
            "coverage_reasons": f["coverage_reasons"], "error_code": f["error_code"],
            **by_file[f["id"]],
            "outcome": rf["status"] if rf else "awaiting",
            "outcome_reason": rf["reason_code"] if rf else None,
            "downloadable": bool(rf and run is not None and rf["status"] == "verified"
                                 and rf["output_key"] and run["state"] == "completed"),
        })
    return {
        "totals": totals,
        "by_type": [{"entity": e, **counts} for e, counts in sorted(by_type.items())],
        "files": file_views,
        "coverage": {key: coverage.get(key, 0) for key in ("scanned", "partial", "not_scanned", "failed")},
        "not_redacted_reasons": [{"reason": r, "count": n} for r, n in reasons.most_common()],
        "redaction_log": redaction_log,
        "run": run_view,
        "files_state": scan["files_state"],
        "files_deleted_ms": scan["files_deleted_ms"],
        "expires_ms": scan["expires_ms"],
        "from_snapshot": False,
    }


def results(store: Store, scan_id: str) -> dict[str, Any]:
    """Live numbers while the files exist; the saved copy after deletion."""
    scan = store.get_scan(scan_id)
    if scan is None:
        raise StoreError("scan_not_found")
    if scan["files_state"] != "present" and scan["results_snapshot"]:
        return {**scan["results_snapshot"], "files_state": scan["files_state"],
                "files_deleted_ms": scan["files_deleted_ms"], "expires_ms": scan["expires_ms"],
                "from_snapshot": True,
                "files": [{**f, "downloadable": False} for f in scan["results_snapshot"]["files"]]}
    return summarize(store, scan_id)
