"""Scan Results numbers (results.py): every finding has exactly one outcome, so
detected = redacted + not redacted + awaiting holds for totals, types and
files; counts survive "Delete Scan Files Now" (ui design 2D). Invented values."""

from test_decisions import PHONE_AND_EMAIL
from test_worker import EMAIL_TEXT, env, make_scan, make_worker  # noqa: F401  (fixture)

from pii_app.pipeline import Pipeline
from pii_app.store.retention import delete_scan_files
from pii_app.transform.redaction_service import RedactionService
from pii_app.transform.results import results, summarize


def scanned(store, storage, contents, extension=".txt"):
    scan_id = make_scan(store, storage, contents, extension)
    make_worker(store, storage).run_once()
    return scan_id


def approve(store, storage, scan_id):
    svc = RedactionService(store, storage, Pipeline())
    svc.approve(scan_id, "alex", "label", store.snapshot_hashes(scan_id, "label"), {})
    return svc


def balanced(counts):
    return counts["detected"] == counts["redacted"] + counts["not_redacted"] + counts["awaiting"]


def test_before_approval_everything_awaits(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL, b"nothing here\n"])
    summary = summarize(store, scan_id)
    assert summary["totals"] == {"detected": 2, "redacted": 0, "not_redacted": 0, "awaiting": 2}
    assert summary["run"] is None
    assert summary["coverage"] == {"scanned": 2, "partial": 0, "not_scanned": 0, "failed": 0}
    assert [f["outcome"] for f in summary["files"]] == ["awaiting", "awaiting"]
    assert summary["redaction_log"] == []  # nothing is decided yet


# PRD R1, R3
def test_after_the_run_outcomes_and_reasons_add_up(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL, EMAIL_TEXT], extension=".txt")
    store.set_type_decision(scan_id, "PHONE", "keep", None, "Helpline", "alex")
    svc = approve(store, storage, scan_id)
    running = summarize(store, scan_id)
    assert running["run"]["state"] == "queued" and running["totals"]["awaiting"] == 3
    svc.run_once()

    summary = summarize(store, scan_id)
    assert summary["totals"] == {"detected": 3, "redacted": 2, "not_redacted": 1, "awaiting": 0}
    assert summary["not_redacted_reasons"] == [{"reason": "kept_by_reviewer", "count": 1}]
    assert {t["entity"]: t["redacted"] for t in summary["by_type"]} == {"EMAIL": 2, "PHONE": 0}
    assert all(balanced(c) for c in [summary["totals"], *summary["by_type"], *summary["files"]])
    assert [f["downloadable"] for f in summary["files"]] == [True, True]
    assert summary["run"]["files_done"] == summary["run"]["files_total"] == 2
    assert summary["run"]["approved_by"] == "alex"

    # "What Was Redacted": per file and data type, with the style or the reason code.
    first, second = (f["file_id"] for f in summary["files"])
    assert summary["redaction_log"] == [
        {"file_id": first, "entity": "EMAIL", "result": "redacted", "style": "label",
         "reason": None, "count": 1},
        {"file_id": first, "entity": "PHONE", "result": "not_redacted", "style": None,
         "reason": "kept_by_reviewer", "count": 1},
        {"file_id": second, "entity": "EMAIL", "result": "redacted", "style": "label",
         "reason": None, "count": 1},
    ]
    assert "Helpline" not in str(summary)  # the reviewer's Keep reason is not in the log


# PRD R4, R6
def test_a_file_that_cannot_be_redacted_counts_as_not_redacted_with_its_reason(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [EMAIL_TEXT], extension=".yaml")  # no writer for YAML
    approve(store, storage, scan_id).run_once()
    summary = summarize(store, scan_id)
    assert summary["totals"]["not_redacted"] == 1
    assert summary["not_redacted_reasons"] == [{"reason": "format_not_supported", "count": 1}]
    assert summary["files"][0]["outcome"] == "not_redacted"
    [entry] = summary["redaction_log"]
    assert (entry["result"], entry["style"], entry["reason"]) == (
        "not_redacted", None, "format_not_supported")


def test_findings_from_a_rescan_after_approval_await_review(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [EMAIL_TEXT])
    approve(store, storage, scan_id).run_once()
    store.requeue_scan(scan_id, {"pack": "GDPR"}, "cfg2")
    make_worker(store, storage).run_once()
    assert summarize(store, scan_id)["totals"]["awaiting"] == 1  # new occurrence, old approval


def test_counts_stay_after_files_are_deleted(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL])
    approve(store, storage, scan_id).run_once()
    before = summarize(store, scan_id)
    delete_scan_files(store, storage, scan_id, "user_request")
    after = results(store, scan_id)
    assert after["from_snapshot"] is True and after["files_state"] == "deleted"
    assert after["totals"] == before["totals"]
    assert after["files_deleted_ms"] is not None
    assert [f["downloadable"] for f in after["files"]] == [False]


# Regression: summarize loaded every current finding (resolve_decisions) and every
# approval item into Python just to count them, on each 3 s poll of a large scan.
# The counts now come from one grouped query. Found by /review on 2026-11-14 (PR #1).
def test_counts_come_from_the_database_not_every_finding(env, monkeypatch):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL, EMAIL_TEXT])
    store.set_type_decision(scan_id, "PHONE", "keep", None, "Helpline", "alex")
    approve(store, storage, scan_id).run_once()
    expected = summarize(store, scan_id)

    def loads_every_finding(*_args, **_kwargs):
        raise AssertionError("summarize must not load every finding")

    monkeypatch.setattr(store, "resolve_decisions", loads_every_finding)
    assert "items" not in store.current_run(scan_id)  # no per-finding rows either
    assert summarize(store, scan_id) == expected
