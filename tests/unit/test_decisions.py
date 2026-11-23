"""ui ET2: canonical occurrence positions, detector/chunk merging, type rules with
precedence (ui eng D22, D27) and decision carry-over across re-scans."""

import pytest
from test_worker import EMAIL_TEXT, env, make_scan, make_worker  # noqa: F401  (fixture)

from pii_app.schema import Anchor, Fingerprint, StoredFinding
from pii_app.store.store import AssetRecord, StoreError, canonical_position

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


# Regression: saving a batch ran a SELECT plus an INSERT or UPDATE per finding, so a
# 2 GB CSV made millions of round trips inside the fenced write transaction (holding
# SQLite's write lock). Findings are now merged per batch and written in bulk.
# Found by /review on 2026-11-14 (PR #1).
def test_a_batch_writes_findings_in_bulk(env):  # noqa: F811
    import sqlalchemy as sa
    from sqlalchemy import event

    from pii_app.store import store as store_mod

    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT])
    _scan, lease = store.claim_next_scan({}, 60_000)
    file = store.list_scan_files(scan_id)[0]
    record = AssetRecord(locator="upload/0", asset_digest="d", scan_config_hash="c",
                         coverage="full", tier="CONFIDENTIAL", metadata={})
    # One value seen before this batch, by the "model" detector.
    store.add_file_batch(lease, file["id"], record, [_finding("text", 0, 5, "model", "d0")])

    batch = [_finding("text", 100 + 10 * i, 105 + 10 * i, detector, f"d{i % 100}")
             for i in range(300) for detector in (("rules",) if i % 2 else ("rules", "model"))]
    statements = []
    listener = lambda *args: statements.append(1)  # noqa: E731
    event.listen(store.engine, "before_cursor_execute", listener)
    store.add_file_batch(lease, file["id"], record, batch)
    event.remove(store.engine, "before_cursor_execute", listener)
    assert len(statements) < 30  # not one or more per finding

    with store.engine.connect() as conn:
        rows = conn.execute(sa.select(store_mod.findings.c.value_digest,
                                      store_mod.findings.c.detectors)).all()
    detectors = {digest: sorted(found) for digest, found in rows}
    assert len(detectors) == 100  # one finding per distinct value
    assert detectors["d0"] == ["model", "rules"]  # merged with the earlier row
    # Value d<k> appears at i = k, k+100, k+200 (same parity): even ones were also
    # found by the model.
    assert all(detectors[f"d{k}"] == (["model", "rules"] if k % 2 == 0 else ["rules"])
               for k in range(1, 100))
    with store.engine.connect() as conn:  # mid-file: rows saved, not yet the file's results
        occurrences = conn.execute(sa.select(store_mod.occurrences.c.locus_start,
                                             store_mod.occurrences.c.finding_id)
                                   .where(store_mod.occurrences.c.scan_file_id == file["id"])
                                   ).all()
        digest_of = dict(conn.execute(sa.select(store_mod.findings.c.id,
                                                store_mod.findings.c.value_digest)).all())
    assert len(occurrences) == 301  # every position, plus the earlier one
    by_start = {start: digest_of[finding_id] for start, finding_id in occurrences}
    assert by_start[100] == "d0" and by_start[110] == "d1" and by_start[1100] == "d0"


def test_a_batch_rewrites_a_value_stored_under_a_retired_key(env):  # noqa: F811
    import sqlalchemy as sa

    from pii_app.schema import Fingerprint
    from pii_app.store import store as store_mod

    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT])
    _scan, lease = store.claim_next_scan({}, 60_000)
    file = store.list_scan_files(scan_id)[0]
    record = AssetRecord(locator="upload/0", asset_digest="d", scan_config_hash="c",
                         coverage="full", tier="CONFIDENTIAL", metadata={})
    old = _finding("text", 0, 5, "rules", "old-digest")
    store.add_file_batch(lease, file["id"], record, [old])
    rotated = _finding("text", 0, 5, "model", "new-digest").model_copy(update={
        "fingerprint": Fingerprint(key_id="k2", normalization_version="1", digest="new-digest",
                                   retired={"k1": "old-digest"})})
    store.add_file_batch(lease, file["id"], record, [rotated])
    with store.engine.connect() as conn:
        rows = conn.execute(sa.select(store_mod.findings.c.key_id, store_mod.findings.c.value_digest,
                                      store_mod.findings.c.detectors)).all()
    assert [tuple(r) for r in rows] == [("k2", "new-digest", ["model", "rules"])]  # one row


# Decided 2026-11-14 (PR #1 review): clearing a type rule deleted the only row that
# named who decided, so it left no trace. Every decision set or cleared (type rule
# or single finding) is now recorded with who and when, and the record survives
# file deletion.
def _events(store, scan_id):
    import sqlalchemy as sa

    from pii_app.store import store as store_mod

    with store.engine.connect() as conn:
        return [(r.kind, r.entity, r.action, r.decision, r.reason, r.actor) for r in conn.execute(
            sa.select(store_mod.decision_events).where(store_mod.decision_events.c.scan_id == scan_id)
            .order_by(store_mod.decision_events.c.id))]  # the order the changes happened


def test_every_decision_change_is_recorded_with_who(env):  # noqa: F811
    from pii_app.store.retention import delete_scan_files

    store, storage = env
    scan_id = _scanned(store, storage, [PHONE_AND_EMAIL])
    phone = next(r for r in store.resolve_decisions(scan_id) if r["entity"] == "PHONE")
    store.set_type_decision(scan_id, "PHONE", "keep", None, "Helpline", "alex")
    store.clear_type_decision(scan_id, "PHONE", "sam")
    store.set_occurrence_decision(phone["occurrence_id"], "redact", "blackout", None, "alex")
    store.set_occurrence_decision(phone["occurrence_id"], None, None, None, "sam")

    expected = [("type", "PHONE", "set", "keep", "Helpline", "alex"),
                ("type", "PHONE", "cleared", None, None, "sam"),
                ("finding", "PHONE", "set", "redact", None, "alex"),
                ("finding", "PHONE", "cleared", None, None, "sam")]
    assert _events(store, scan_id) == expected
    delete_scan_files(store, storage, scan_id, "user_request")
    assert _events(store, scan_id) == expected  # the audit trail stays


# Regression (2026-11-16 /review of PR #2, found by both Codex passes): in a re-scan
# saved in batches, every batch after the first copied decisions from the run being
# written (which held only the first batch), so later findings lost their decision.
def test_decisions_carry_over_into_every_batch_of_a_rescan(env):  # noqa: F811
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT])
    record = AssetRecord(locator="upload/0", asset_digest="d", scan_config_hash="c",
                         coverage="full", tier="CONFIDENTIAL", metadata={})

    def scan_in_two_batches():
        _scan, lease = store.claim_next_scan({}, 60_000)
        file = store.list_scan_files(scan_id)[0]
        store.add_file_batch(lease, file["id"], record, [_finding("text", 0, 5, digest="d1")])
        store.add_file_batch(lease, file["id"], record, [_finding("text", 10, 15, digest="d2")])
        store.finish_scan_file(lease, file["id"], record, "scanned", [])
        store.release_scan(lease, scan_id, "completed")

    scan_in_two_batches()
    for row in store.resolve_decisions(scan_id):
        store.set_occurrence_decision(row["occurrence_id"], "keep", None, "Helpline", "alex")
    store.requeue_scan(scan_id, {}, "cfg2")
    scan_in_two_batches()
    after = store.resolve_decisions(scan_id)
    assert len(after) == 2
    assert [(r["decision"], r["provenance"]) for r in after] == [("keep", "occurrence")] * 2


# --- gap T33: a finding that needs review starts as Keep ---------------------------------

def _mark_for_review(store, scan_id, entity):
    """Make the scan's findings of one entity look like review-band model findings."""
    import sqlalchemy as sa

    from pii_app.resolution.resolve import REVIEW
    from pii_app.store.store import occurrences

    ids = [r["occurrence_id"] for r in store.resolve_decisions(scan_id) if r["entity"] == entity]
    with store.engine.begin() as conn:
        conn.execute(sa.update(occurrences).where(occurrences.c.id.in_(ids))
                     .values(validation=REVIEW))
    return ids


# gap T33
def test_a_finding_that_needs_review_starts_as_keep(env):  # noqa: F811
    store, storage = env
    scan_id = _scanned(store, storage, [PHONE_AND_EMAIL, PHONE_AND_EMAIL])
    phones = _mark_for_review(store, scan_id, "PHONE")

    resolved = store.resolve_decisions(scan_id)
    assert {(r["entity"], r["decision"], r["provenance"], r["reason"]) for r in resolved} == {
        ("PHONE", "keep", "default:needs_review", None),
        ("EMAIL", "redact", "default", None)}  # an accepted finding still starts as Redact

    # The reviewer's own decision wins, then a type rule; undoing returns to the default.
    store.set_occurrence_decision(phones[0], "redact", None, None, "alex")
    by_id = {r["occurrence_id"]: r for r in store.resolve_decisions(scan_id)}
    assert (by_id[phones[0]]["decision"], by_id[phones[0]]["provenance"]) == ("redact", "occurrence")
    assert by_id[phones[1]]["provenance"] == "default:needs_review"

    store.set_type_decision(scan_id, "PHONE", "redact", None, None, "alex")
    by_id = {r["occurrence_id"]: r for r in store.resolve_decisions(scan_id)}
    assert (by_id[phones[1]]["decision"], by_id[phones[1]]["provenance"]) == ("redact", "rule:PHONE")

    store.clear_type_decision(scan_id, "PHONE", "alex")
    store.set_occurrence_decision(phones[0], None, None, None, "alex")
    assert {r["provenance"] for r in store.resolve_decisions(scan_id)
            if r["entity"] == "PHONE"} == {"default:needs_review"}


# gap T33
def test_kept_for_review_stays_in_the_copy_and_is_reported_as_such(env):  # noqa: F811
    from pii_app.pipeline import Pipeline
    from pii_app.transform.preview import build_preview
    from pii_app.transform.redaction_service import RedactionService
    from pii_app.transform.results import summarize

    store, storage = env
    scan_id = _scanned(store, storage, [PHONE_AND_EMAIL])
    _mark_for_review(store, scan_id, "PHONE")

    preview = build_preview(store, storage, scan_id, 1, "label")
    assert preview["totals"] == {"redact": 1, "keep": 1, "keep_needs_review": 1}
    assert {(r["entity"], r["decision"], r["provenance"]) for r in preview["rows"]} == {
        ("PHONE", "keep", "default:needs_review"), ("EMAIL", "redact", "default")}

    svc = RedactionService(store, storage, Pipeline())
    svc.approve(scan_id, "alex", "label", store.snapshot_hashes(scan_id, "label"), {})
    svc.run_once()

    summary = summarize(store, scan_id)
    assert summary["totals"] == {"detected": 2, "redacted": 1, "not_redacted": 1, "awaiting": 0,
                                 "unique": {"detected": 2, "redacted": 1, "not_redacted": 1, "awaiting": 0}}
    assert summary["not_redacted_reasons"] == [{"reason": "kept_needs_review", "count": 1}]
    [file] = svc.outputs(scan_id)["files"]
    body = b"".join(svc.open_output(scan_id, file["scan_file_id"])[1]).decode()
    assert "98765 43210" in body and "alex.morgan@example.com" not in body


# web W35: a number-type span without a digit is kept until a person decides, like a
# review-band finding
def test_a_span_without_digits_starts_as_keep(env):  # noqa: F811
    import sqlalchemy as sa

    from pii_app.resolution.resolve import NO_DIGITS
    from pii_app.store.store import occurrences

    store, storage = env
    scan_id = _scanned(store, storage, [PHONE_AND_EMAIL])
    phones = [r["occurrence_id"] for r in store.resolve_decisions(scan_id) if r["entity"] == "PHONE"]
    with store.engine.begin() as conn:
        conn.execute(sa.update(occurrences).where(occurrences.c.id.in_(phones)).values(validation=NO_DIGITS))
    assert {(r["entity"], r["decision"], r["provenance"]) for r in store.resolve_decisions(scan_id)} == {
        ("PHONE", "keep", "default:needs_review"), ("EMAIL", "redact", "default")}
