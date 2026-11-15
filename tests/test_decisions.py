"""ET2: canonical occurrence positions, detector/chunk merging, type rules with
precedence (eng D22, D27) and decision carry-over across re-scans."""

import pytest
from test_worker import EMAIL_TEXT, env, make_scan, make_worker  # noqa: F401  (fixture)

from pii_app.schema import Anchor, Fingerprint, StoredFinding
from pii_app.store import AssetRecord, StoreError, canonical_position

PHONE_AND_EMAIL = b"Phone: +91 98765 43210, email alex.morgan@example.com\n"


def test_canonical_position_for_chunks_and_other_anchors():
    assert canonical_position("txt/chars/1000-5000", 10, 25) == ("txt/chars", 1010, 1025)
    assert canonical_position("csv/row/3/col/email", 0, 5) == ("csv/row/3/col/email", 0, 5)


def _finding(path, start, end, detector="rules", digest="d1"):
    return StoredFinding(
        segment_id="s1", start=start, end=end, entity="EMAIL", detector=detector, id="x",
        anchor=Anchor(path=path), internal_label="CONFIDENTIAL", mappings=[],
        structural_path="txt", validation="v",
        fingerprint=Fingerprint(key_id="k1", normalization_version="1", digest=digest))


def test_overlapping_chunks_and_detectors_merge_into_one_occurrence(env):  # noqa: F811
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT])
    scan, lease = store.claim_next_scan({}, 60_000)
    file = store.list_scan_files(scan_id)[0]
    stored = [
        _finding("txt/chars/0-1000", 900, 920),                       # chunk 1
        _finding("txt/chars/800-2000", 100, 120),                     # same span, chunk 2
        _finding("txt/chars/0-1000", 900, 920, detector="model"),     # second detector
    ]
    count = store.record_scan_file(lease, file["id"], AssetRecord(
        locator="upload/0", asset_digest="d", scan_config_hash="c", coverage="full",
        tier="CONFIDENTIAL", metadata={}), stored, coverage="scanned", coverage_reasons=[])
    assert count == 1
    [occurrence] = store.list_occurrences(file["id"])
    assert (occurrence["locus"], occurrence["locus_start"], occurrence["locus_end"]) == (
        "txt/chars", 900, 920)
    assert occurrence["detectors"] == ["model", "rules"]


def _scanned(store, storage, contents):
    scan_id = make_scan(store, storage, contents)
    make_worker(store, storage).run_once()
    return scan_id


def test_type_rule_applies_unless_a_finding_overrides_it(env):  # noqa: F811
    store, storage = env
    scan_id = _scanned(store, storage, [PHONE_AND_EMAIL, PHONE_AND_EMAIL])
    store.set_type_decision(scan_id, "PHONE", "keep", None, "Company helpline", "alex")
    phones = [r for r in store.resolve_decisions(scan_id) if r["entity"] == "PHONE"]
    assert len(phones) == 2
    assert {(r["decision"], r["provenance"], r["reason"]) for r in phones} == {
        ("keep", "rule:PHONE", "Company helpline")}

    store.set_occurrence_decision(phones[0]["occurrence_id"], "redact", "blackout", None, "alex")
    by_id = {r["occurrence_id"]: r for r in store.resolve_decisions(scan_id)}
    assert (by_id[phones[0]["occurrence_id"]]["decision"],
            by_id[phones[0]["occurrence_id"]]["provenance"]) == ("redact", "occurrence")
    assert by_id[phones[1]["occurrence_id"]]["provenance"] == "rule:PHONE"

    emails = [r for r in by_id.values() if r["entity"] == "EMAIL"]
    assert {(r["decision"], r["provenance"]) for r in emails} == {("redact", "default")}


def test_keep_always_needs_a_reason(env):  # noqa: F811
    store, storage = env
    scan_id = _scanned(store, storage, [PHONE_AND_EMAIL])
    occurrence = store.resolve_decisions(scan_id)[0]
    for call in (lambda: store.set_type_decision(scan_id, "PHONE", "keep", None, " ", "alex"),
                 lambda: store.set_occurrence_decision(occurrence["occurrence_id"], "keep",
                                                       None, None, "alex")):
        with pytest.raises(StoreError) as error:
            call()
        assert error.value.code == "keep_reason_required"


def test_rule_covers_findings_from_a_later_rescan(env):  # noqa: F811
    store, storage = env
    scan_id = _scanned(store, storage, [PHONE_AND_EMAIL])
    store.set_type_decision(scan_id, "EMAIL", "keep", None, "Shared inbox", "alex")
    store.requeue_scan(scan_id, {"pack": "GDPR"}, "cfg2")
    make_worker(store, storage).run_once()
    emails = [r for r in store.resolve_decisions(scan_id) if r["entity"] == "EMAIL"]
    assert [(r["decision"], r["provenance"]) for r in emails] == [("keep", "rule:EMAIL")]


def test_finding_decision_carries_over_a_rescan_by_position(env):  # noqa: F811
    store, storage = env
    scan_id = _scanned(store, storage, [PHONE_AND_EMAIL])
    phone = next(r for r in store.resolve_decisions(scan_id) if r["entity"] == "PHONE")
    store.set_occurrence_decision(phone["occurrence_id"], "keep", None, "Helpline", "alex")

    store.requeue_scan(scan_id, {"pack": "GDPR"}, "cfg2")
    make_worker(store, storage).run_once()
    after = next(r for r in store.resolve_decisions(scan_id) if r["entity"] == "PHONE")
    assert after["occurrence_id"] != phone["occurrence_id"]  # a new run's row
    assert (after["decision"], after["reason"], after["provenance"]) == (
        "keep", "Helpline", "occurrence")


# Regressions: a decision on a finding from a past run returned 200 and did
# nothing; one made while the scan was re-running could be lost; and a file that
# failed on a re-scan orphaned its earlier decisions. Found by /review on
# 2026-11-14 (PR #1).
def test_a_decision_on_a_past_runs_finding_is_refused(env):  # noqa: F811
    store, storage = env
    scan_id = _scanned(store, storage, [PHONE_AND_EMAIL])
    old = next(r for r in store.resolve_decisions(scan_id) if r["entity"] == "PHONE")
    store.requeue_scan(scan_id, {"pack": "GDPR"}, "cfg2")
    make_worker(store, storage).run_once()
    with pytest.raises(StoreError) as caught:
        store.set_occurrence_decision(old["occurrence_id"], "keep", None, "Helpline", "alex")
    assert caught.value.code == "occurrence_not_current"


def test_no_finding_decisions_while_the_scan_runs(env):  # noqa: F811
    store, storage = env
    scan_id = _scanned(store, storage, [PHONE_AND_EMAIL])
    phone = next(r for r in store.resolve_decisions(scan_id) if r["entity"] == "PHONE")
    store.requeue_scan(scan_id, {"pack": "GDPR"}, "cfg2")  # queued again
    with pytest.raises(StoreError) as caught:
        store.set_occurrence_decision(phone["occurrence_id"], "keep", None, "Helpline", "alex")
    assert caught.value.code == "scan_busy"


def test_decisions_survive_a_rescan_where_the_file_failed(env):  # noqa: F811
    from test_worker import crashing_child

    store, storage = env
    scan_id = _scanned(store, storage, [PHONE_AND_EMAIL])
    phone = next(r for r in store.resolve_decisions(scan_id) if r["entity"] == "PHONE")
    store.set_occurrence_decision(phone["occurrence_id"], "keep", None, "Helpline", "alex")

    store.requeue_scan(scan_id, {"pack": "GDPR"}, "cfg2")
    make_worker(store, storage, child_target=crashing_child).run_once()  # the file fails
    assert store.list_scan_files(scan_id)[0]["stage"] == "failed"

    store.requeue_scan(scan_id, {"pack": "GDPR"}, "cfg3")
    make_worker(store, storage).run_once()  # and succeeds again
    after = next(r for r in store.resolve_decisions(scan_id) if r["entity"] == "PHONE")
    assert (after["decision"], after["reason"], after["provenance"]) == (
        "keep", "Helpline", "occurrence")


def test_requeue_only_from_finished_states(env):  # noqa: F811
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT])
    with pytest.raises(StoreError):
        store.requeue_scan(scan_id, {}, "cfg")  # still queued
