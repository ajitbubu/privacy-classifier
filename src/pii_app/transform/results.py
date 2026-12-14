"""Scan Results numbers (ui design 1A, 1C, 2A; ui eng D24-D26): the
ResultsAggregator of the eng plan (ui eng D3).

Every current finding has exactly one outcome, so detected = redacted + not
redacted + awaiting holds for the totals, each data type and each file:

  awaiting      no approval covers it yet (none made, made before a re-scan
                found it, or its file is still being redacted)
  redacted      approved Redact, and its file's redacted copy was verified
  not_redacted  approved Keep, with where the Keep came from (web W14, PRD R6):
                "dismissed" (a reviewer kept that one finding), "report_only" (its
                data type is reported, not redacted) or "kept_needs_review" (kept
                only because nobody confirmed the finding); or approved Redact in a
                file that could not be redacted (the file's reason code). Counts
                saved before W14 say "kept_by_reviewer" for the first two.

redaction_log ("What Was Redacted") lists the decided findings per file and
data type: how many were redacted and in which style, and how many were not,
with the reason code. A reviewer's Keep reason (free text) is not included.

web W12 (PRD R2): every count is also given in unique values, the same value counted
once wherever it appears (known by its keyed digest, never seen). A value whose
occurrences ended differently counts once in each outcome, so unique counts are shown
beside occurrences and never summed. PRD R10: `partial` says when the counts cover only
part of the scan (it is running, paused or was stopped before every file was scanned).

Only counts, ids and fixed codes; no values, masked or otherwise.
"""

from collections import Counter
from typing import Any

from ..store.store import Store, StoreError

PENDING = {"queued", "running"}


KEPT_REASONS = {"review": "kept_needs_review", "occurrence": "dismissed", "rule": "report_only"}


def outcome_of(run: dict[str, Any] | None, scan_file_id: str, decision: str | None,
               kept: str | None) -> tuple[str, str | None]:
    """One current finding's outcome and reason code, given the scan's current redaction run
    (store.current_run), the decision that run's approval made for it (None: not covered) and
    where that decision came from (store.kept_because). Shared by Scan Results and Findings
    (web W25)."""
    if run is None or decision is None:  # no approval covers it
        return "awaiting", None
    file = run["files"].get(scan_file_id)
    if file is None or file["status"] in PENDING:
        return "awaiting", None
    if decision == "keep":
        # gap T33: kept because nobody confirmed it, not because a reviewer chose to.
        return "not_redacted", KEPT_REASONS.get(kept or "", "kept_by_reviewer")
    if file["status"] == "verified":
        return "redacted", None
    return "not_redacted", file["reason_code"] or file["status"]


# PRD R1, R3, R4, R5, R6, X10: results counts
def summarize(store: Store, scan_id: str) -> dict[str, Any]:
    scan = store.get_scan(scan_id)
    if scan is None:  # callers look the scan up first
        raise StoreError("scan_not_found")
    # Counted in the database: a large scan has far more findings than groups.
    run = store.current_run(scan_id)
    approval = run["approval_id"] if run else None
    return _summary(scan, store.list_scan_files(scan_id), run,
                    store.outcome_counts(scan_id, approval),
                    store.outcome_values(scan_id, approval))


def _summary(scan: dict[str, Any], files: list[dict[str, Any]], run: dict[str, Any] | None,
             groups: list[tuple[Any, ...]], values: list[tuple[Any, ...]]) -> dict[str, Any]:
    """One scan's numbers from its rows as the store reads them (summarize, or results_of for
    many scans at once)."""

    def outcome(scan_file_id: str, decision: str | None,
                kept: str | None) -> tuple[str, str | None]:
        return outcome_of(run, scan_file_id, decision, kept)

    def empty() -> dict[str, Any]:
        return {"detected": 0, "redacted": 0, "not_redacted": 0, "awaiting": 0}

    totals, by_file = empty(), {f["id"]: empty() for f in files}
    by_type: dict[str, dict[str, int]] = {}
    # web W12 (PRD R2): the distinct values behind each count, by their keyed digests
    seen: dict[tuple[str, ...], set[tuple[Any, ...]]] = {}
    for scan_file_id, entity, key_id, digest, decision, kept in values:
        result, _ = outcome(scan_file_id, decision, kept)
        value = (entity, key_id, digest)
        for scope in (("total",), ("type", entity), ("file", scan_file_id)):
            for column in ("detected", result):
                seen.setdefault((*scope, column), set()).add(value)

    def unique(*scope: str) -> dict[str, int]:
        return {column: len(seen.get((*scope, column), ()))
                for column in ("detected", "redacted", "not_redacted", "awaiting")}
    reasons: Counter[str] = Counter()
    log: Counter[tuple[Any, ...]] = Counter()
    for scan_file_id, entity, decision, style, kept, count in groups:
        result, reason = outcome(scan_file_id, decision, kept)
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
            "extension": f["extension"], "unique": unique("file", f["id"]),  # web W12 (PRD R4, R2)
            "coverage_reasons": f["coverage_reasons"], "error_code": f["error_code"],
            **by_file[f["id"]],
            "outcome": rf["status"] if rf else "awaiting",
            "outcome_reason": rf["reason_code"] if rf else None,
            # gap T146: which check refused the copy (a fixed code), when a writer named one
            "outcome_detail": rf.get("reason_detail") if rf else None,
            # web W14 (PRD R7): what the re-scan of a refused copy still found, never a value
            "residuals": (rf.get("residuals") or []) if rf else [],
            "downloadable": bool(rf and run is not None and rf["status"] == "verified"
                                 and rf["output_key"] and run["state"] == "completed"),
        })
    # PRD R10: the counts cover part of the scan while it runs, is paused, or after a stop
    # that left files unscanned
    unscanned = sum(1 for f in files if f["stage"] in ("queued", "not_scanned"))
    partial = (scan["state"] if scan["state"] in ("running", "paused", "stopped") and
               (scan["state"] != "stopped" or unscanned) else None)
    return {
        "totals": {**totals, "unique": unique("total")},
        "partial": {"reason": partial, "files_not_scanned": unscanned} if partial else None,
        "by_type": [{"entity": e, **counts, "unique": unique("type", e)}
                    for e, counts in sorted(by_type.items())],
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


def _snapshot(scan: dict[str, Any]) -> dict[str, Any] | None:
    """The saved copy once the files are gone, else None."""
    if scan["files_state"] == "present" or not scan["results_snapshot"]:
        return None
    return {**scan["results_snapshot"], "files_state": scan["files_state"],
            "files_deleted_ms": scan["files_deleted_ms"], "expires_ms": scan["expires_ms"],
            "from_snapshot": True,
            "files": [{**f, "downloadable": False} for f in scan["results_snapshot"]["files"]]}


def results(store: Store, scan_id: str) -> dict[str, Any]:
    """Live numbers while the files exist; the saved copy after deletion."""
    scan = store.get_scan(scan_id)
    if scan is None:
        raise StoreError("scan_not_found")
    return _snapshot(scan) or summarize(store, scan_id)


# web W135: the Overview counts every listed scan; a few queries in all, not several per scan
RESULTS_BATCH = 25


def results_of(store: Store, scans: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """results() for each of these scans (rows from store.list_scans), by scan id. Live scans
    are read RESULTS_BATCH at a time (review fix, web W135): a few queries a batch, and never
    every scan's outcome values in memory at once."""
    out = {s["id"]: snap for s in scans if (snap := _snapshot(s)) is not None}
    live = [s for s in scans if s["id"] not in out]
    for start in range(0, len(live), RESULTS_BATCH):
        batch = live[start:start + RESULTS_BATCH]
        ids = [s["id"] for s in batch]
        runs = store.current_runs(ids)
        approvals = {i: (runs[i]["approval_id"] if i in runs else None) for i in ids}
        files = store.list_scan_files_of(ids)
        groups = store.outcome_counts_of(approvals)
        values = store.outcome_values_of(approvals)
        for s in batch:
            out[s["id"]] = _summary(s, files.get(s["id"], []), runs.get(s["id"]),
                                    groups.get(s["id"], []), values.get(s["id"], []))
    return out
