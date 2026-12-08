"""Store: migrations, run leases with fencing, finding upserts and the alert
outbox (Wave 0, gap T3 + eng D2/D4/D5/D6).

Runs on SQLite always, and on Postgres when PII_TEST_POSTGRES_URL points at a
disposable test database (its tables are dropped).
"""

import json
import os
import threading

import pytest
import sqlalchemy as sa

from pii_app.schema import Anchor, Fingerprint, RecordIdentity, StoredFinding
from pii_app.store import store as store_mod
from pii_app.store.store import AssetRecord, LeaseLost, Store, StoreError

ENGINES = ["sqlite"]
if os.getenv("PII_TEST_POSTGRES_URL"):
    ENGINES.append("postgres")


class Clock:
    def __init__(self, now=1_000_000):
        self.now = now

    def __call__(self):
        return self.now


def _reset_postgres(url):
    engine = sa.create_engine(url)
    with engine.begin() as conn:
        # Every table there is, so a table added by a later migration is dropped too.
        existing = sa.MetaData()
        existing.reflect(bind=conn)
        existing.drop_all(bind=conn)
    engine.dispose()


@pytest.fixture(params=ENGINES)
def url(request, tmp_path):
    if request.param == "sqlite":
        return f"sqlite:///{tmp_path / 'store.db'}"
    pg = os.environ["PII_TEST_POSTGRES_URL"]
    _reset_postgres(pg)
    return pg


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(url, clock):
    store_mod.migrate(url)
    instance = Store(url, clock=clock)
    yield instance
    instance.close()


def finding(digest="d1", key_id="k1", retired=None, path="csv/email", detector="rules",
            record_identity=None):
    return StoredFinding(
        segment_id="s1", start=0, end=5, entity="EMAIL", detector=detector,
        id="x", anchor=Anchor(path="csv/row/2"), internal_label="CONFIDENTIAL",
        mappings=[], structural_path=path,
        record_identity=record_identity,
        fingerprint=Fingerprint(key_id=key_id, normalization_version="1", digest=digest,
                                retired=retired or {}),
    )


def asset(locator="a.csv"):
    return AssetRecord(locator=locator, asset_digest="sz:1", scan_config_hash="c",
                       coverage="full", tier="CONFIDENTIAL", metadata={})


def start(store, source_id, stale_after=60_000):
    return store.start_run(source_id, {"job": "t"}, {"policy": "p"}, stale_after)


# --- schema ------------------------------------------------------------------------


def test_unmigrated_store_refuses_to_open(url):
    if url.startswith("sqlite"):
        with pytest.raises(StoreError) as error:
            Store(url)
        assert error.value.code == "store_not_migrated"


def test_schema_version_mismatch_refuses_to_open(store, url):
    with store.engine.begin() as conn:
        conn.exec_driver_sql("UPDATE alembic_version SET version_num = '9999'")
    with pytest.raises(StoreError) as error:
        Store(url)
    assert error.value.code == "store_schema_version_mismatch"


# web W61: an owner per scheduled source, keyed by name, audited; migration 0033 rolls back
def test_source_owner_set_before_and_after_the_first_run(store):
    store.ensure_source("share", "fs")
    store.add_folder_source("finance", "/tmp/finance", None, "admin", scan_now=False)
    first = store.set_source_owner("share", "  HR Ops team  ", "asha")
    assert first["owner"] == "HR Ops team" and first["set_by"] == "asha"
    store.set_source_owner("finance", "Finance", "asha")  # saved, not yet run
    store.set_source_owner("share", "People team", "ravi")  # a change keeps one row
    owners = store.source_owners()
    assert set(owners) == {"share", "finance"}
    assert owners["share"]["owner"] == "People team" and owners["share"]["set_by"] == "ravi"
    events = [e["action"] for e in store.source_events("share")]
    assert events.count("owner_set") == 2
    assert all("People team" not in str(e) for e in store.source_events())  # text stays on the row


@pytest.mark.parametrize("name, owner, code", [
    ("nobody", "Team", "source_not_found"),
    ("upload", "Team", "source_not_found"),
    ("share", "   ", "owner_invalid"),
    ("share", "x" * 201, "owner_invalid"),
])
def test_source_owner_refusals(store, name, owner, code):
    store.ensure_source("share", "fs")
    scan_id = store.create_draft_scan("Q3", "alex", retention_days=7)
    target = f"upload:{scan_id}" if name == "upload" else name
    with pytest.raises(StoreError) as error:
        store.set_source_owner(target, owner, "asha")
    assert error.value.code == code
    assert store.source_owners() == {}


def test_source_owners_roll_back_and_forward(url):
    if not url.startswith("sqlite"):
        return
    assert store_mod.migrate(url) == store_mod._head_revision()
    assert store_mod.migrate(url, "0032") == "0032"
    engine = sa.create_engine(url)
    with engine.connect() as conn:
        assert "source_owners" not in sa.inspect(conn).get_table_names()
    assert store_mod.migrate(url) == store_mod._head_revision()
    with engine.connect() as conn:
        assert "source_owners" in sa.inspect(conn).get_table_names()
    engine.dispose()


def test_migration_matches_table_definitions(store):
    from alembic.autogenerate import compare_metadata
    from alembic.runtime.migration import MigrationContext

    with store.engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), store_mod.metadata)
    assert diff == []


# redesign E-O1 (web W55): a release with a migration can be reverted. The store rolls back to
# an older revision and forward again; the app refuses a schema ahead of its code otherwise.
def test_the_schema_rolls_back_and_forward(url):
    if not url.startswith("sqlite"):
        return
    assert store_mod.migrate(url) == store_mod._head_revision()
    assert store_mod.migrate(url, "0031") == "0031"
    engine = sa.create_engine(url)
    with engine.connect() as conn:
        assert "counts" not in {c["name"] for c in sa.inspect(conn).get_columns("redaction_files")}
        assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar() == "0031"
    assert store_mod.migrate(url) == store_mod._head_revision()
    with engine.connect() as conn:
        assert "counts" in {c["name"] for c in sa.inspect(conn).get_columns("redaction_files")}
        assert "versions" in {c["name"] for c in sa.inspect(conn).get_columns("redaction_runs")}
    engine.dispose()
    with pytest.raises(StoreError) as error:
        store_mod.migrate(url, "9999")
    assert error.value.code == "migration_revision_unknown"


def test_cli_migrate_to_an_older_revision_asks_for_yes(url, monkeypatch, capsys):
    if not url.startswith("sqlite"):
        return
    import sys

    from pii_app.cli import main

    monkeypatch.setenv("PII_STORE_URL", url)
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "migrate", "--to", "0031"])
    with pytest.raises(SystemExit) as refused:
        main()
    assert refused.value.code == 2
    assert "migrate_to_needs_yes" in capsys.readouterr().err
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "migrate", "--to", "0031", "--yes"])
    main()
    assert json.loads(capsys.readouterr().out) == {"migrated": True, "revision": "0031"}
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "migrate"])
    main()
    assert json.loads(capsys.readouterr().out)["revision"] == store_mod._head_revision()


# Regression: finish_delete deletes approval_items by occurrence_id, but no index
# led with it, so every delete or expiry scanned the whole table. Found by
# /review on 2026-11-14 (PR #1).
def test_approval_items_are_indexed_by_occurrence(store):
    with store.engine.connect() as conn:
        indexes = sa.inspect(conn).get_indexes("approval_items")
    assert any(i["column_names"] == ["occurrence_id"] for i in indexes)


def _upload_scan_with_occurrence(store):
    """Insert the minimum rows for one upload scan with one occurrence."""
    source_id = store.ensure_source("upload-scan-1", "upload")
    run_id, lease = start(store, source_id)
    store.record_asset(lease, asset(), [finding()])
    now = 1
    with store.engine.begin() as conn:
        asset_id = conn.execute(sa.select(store_mod.assets.c.id)).scalar_one()
        finding_id = conn.execute(sa.select(store_mod.findings.c.id)).scalar_one()
        conn.execute(store_mod.scans.insert().values(
            id="scan1", source_id=source_id, name="Q3", state="running", config={},
            config_hash="h", created_by="alex", created_ms=now, files_total=1,
            files_state="present", expires_ms=now + 7 * 86_400_000))
        conn.execute(store_mod.scan_files.insert().values(
            id="f1", scan_id="scan1", asset_id=asset_id, run_id=run_id,
            display_name="file-0.txt", ordinal=0, extension=".txt",
            size_bytes=10, content_sha256="0" * 64, storage_key="k", stage="done",
            coverage="scanned", coverage_reasons=[], findings_count=1))
        row = dict(run_id=run_id, scan_file_id="f1", finding_id=finding_id, locus="text",
                   locus_start=0, locus_end=5, segment_id="s1", segment_start=0,
                   segment_end=5, entity="EMAIL", detectors=["rules"], validation="v")
        conn.execute(store_mod.occurrences.insert().values(id="o1", **row))
    return row


def test_occurrence_identity_is_unique_per_run(store):
    row = _upload_scan_with_occurrence(store)
    with pytest.raises(sa.exc.IntegrityError):
        with store.engine.begin() as conn:
            conn.execute(store_mod.occurrences.insert().values(id="o2", **row))


def test_type_keep_requires_a_reason(store):
    _upload_scan_with_occurrence(store)
    base = dict(scan_id="scan1", decided_by="alex", decided_ms=1)
    with store.engine.begin() as conn:
        conn.execute(store_mod.type_decisions.insert().values(
            entity="PHONE", decision="keep", reason="Company helplines", **base))
        conn.execute(store_mod.type_decisions.insert().values(
            entity="EMAIL", decision="redact", **base))
    with pytest.raises(sa.exc.IntegrityError):
        with store.engine.begin() as conn:
            conn.execute(store_mod.type_decisions.insert().values(
                entity="PERSON", decision="keep", **base))


def test_unsupported_engine_rejected():
    with pytest.raises(StoreError) as error:
        store_mod.create_store_engine("mysql://u:p@localhost/db")
    assert error.value.code == "store_engine_unsupported"


# --- leases --------------------------------------------------------------------------


def test_second_run_while_first_holds_lease_is_skipped(store):
    source = store.ensure_source("share", "fs")
    run1, lease1 = start(store, source)
    run2, lease2 = start(store, source)
    assert lease1 is not None and lease2 is None
    assert store.run(run2).status == "skipped_locked"
    assert store.run(run1).status == "running"


def test_stale_holder_is_marked_abandoned_and_lease_moves(store, clock):
    source = store.ensure_source("share", "fs")
    run1, lease1 = start(store, source, stale_after=1000)
    clock.now += 1001
    run2, lease2 = start(store, source, stale_after=1000)
    assert lease2 is not None and lease2.generation == lease1.generation + 1
    assert store.run(run1).status == "abandoned"


def test_superseded_run_cannot_write_after_takeover(store, clock):
    """gap eng D4: a run that stalls past the timeout and resumes is fenced out."""
    source = store.ensure_source("share", "fs")
    _, old = start(store, source, stale_after=1000)
    clock.now += 1001
    _, new = start(store, source, stale_after=1000)

    with pytest.raises(LeaseLost):
        store.record_asset(old, asset(), [finding()])
    with pytest.raises(LeaseLost):
        store.heartbeat(old)
    with pytest.raises(LeaseLost):
        store.finish_run(old, "completed", {})
    assert store.findings_for_source(source) == []

    store.record_asset(new, asset(), [finding()])
    assert len(store.findings_for_source(source)) == 1


def test_finish_releases_lease_for_next_run(store):
    source = store.ensure_source("share", "fs")
    run1, lease1 = start(store, source)
    store.finish_run(lease1, "completed", {"assets": 0})
    run2, lease2 = start(store, source)
    assert lease2 is not None
    assert store.run(run1).status == "completed"


def test_concurrent_starters_get_exactly_one_lease(store):
    source = store.ensure_source("share", "fs")
    results, barrier = [], threading.Barrier(4)

    def go():
        barrier.wait()
        results.append(start(store, source)[1])

    threads = [threading.Thread(target=go) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sum(lease is not None for lease in results) == 1


def test_source_kind_cannot_change(store):
    store.ensure_source("share", "fs")
    with pytest.raises(StoreError):
        store.ensure_source("share", "sql")


# --- findings ----------------------------------------------------------------------


def test_same_finding_is_new_once(store):
    source = store.ensure_source("share", "fs")
    _, lease = start(store, source)
    assert len(store.record_asset(lease, asset(), [finding()])["new_finding_ids"]) == 1
    assert store.record_asset(lease, asset(), [finding()])["new_finding_ids"] == []


def test_same_value_in_different_records_keeps_stable_record_identity(store):
    source = store.ensure_source("share", "fs")
    _, lease = start(store, source)
    first = RecordIdentity(key_id="k1", digest="a" * 64)
    second = RecordIdentity(key_id="k1", digest="b" * 64)
    result = store.record_asset(lease, asset(), [
        finding(record_identity=first), finding(record_identity=second)])
    rows = store.findings_for_source(source)
    assert len(result["new_finding_ids"]) == 2
    assert {row.record_identity_digest for row in rows} == {"a" * 64, "b" * 64}
    assert {row.structural_path for row in rows} == {"csv/email"}


# sap R11 (review M6): going below 0050 would have to merge findings that differ only by record
# identity; the downgrade is refused with a code, never a raw IntegrityError, and drops nothing.
def test_a_downgrade_below_record_identities_is_refused_not_merged(url, clock):
    store_mod.migrate(url)
    store = Store(url, clock=clock)
    try:
        source = store.ensure_source("share", "fs")
        _, lease = start(store, source)
        store.record_asset(lease, asset(), [
            finding(record_identity=RecordIdentity(key_id="k1", digest="a" * 64)),
            finding(record_identity=RecordIdentity(key_id="k1", digest="b" * 64))])
    finally:
        store.close()
    with pytest.raises(StoreError) as refused:
        store_mod.migrate(url, "0049")
    assert refused.value.code == "migration_downgrade_would_merge_findings"
    reopened = Store(url, clock=clock)
    try:
        assert reopened.schema_revision() == store_mod._head_revision()
        assert len(reopened.findings_for_source(source)) == 2
    finally:
        reopened.close()


def test_record_identity_rotation_rewrites_the_existing_row(store):
    source = store.ensure_source("share", "fs")
    _, lease = start(store, source)
    store.record_asset(lease, asset(), [finding(record_identity=RecordIdentity(
        key_id="k1", digest="a" * 64))])
    result = store.record_asset(lease, asset(), [finding(record_identity=RecordIdentity(
        key_id="k2", digest="b" * 64, retired={"k1": "a" * 64}))])
    [row] = store.findings_for_source(source)
    assert result["new_finding_ids"] == []
    assert (row.record_identity_key_id, row.record_identity_digest) == ("k2", "b" * 64)


def test_second_detector_on_same_value_is_not_new(store):
    source = store.ensure_source("share", "fs")
    _, lease = start(store, source)
    store.record_asset(lease, asset(), [finding(detector="rules")])
    result = store.record_asset(lease, asset(), [finding(detector="model")])
    assert result["new_finding_ids"] == []
    assert store.findings_for_source(source)[0].detectors == ["model", "rules"]


def test_rotation_rewrites_old_key_rows_without_new_findings(store):
    """gap eng D6: after rotation the same value matches via its retired digest."""
    source = store.ensure_source("share", "fs")
    _, lease = start(store, source)
    store.record_asset(lease, asset(), [finding(digest="old", key_id="k1")])
    result = store.record_asset(
        lease, asset(), [finding(digest="new", key_id="k2", retired={"k1": "old"})]
    )
    assert result["new_finding_ids"] == []
    row = store.findings_for_source(source)[0]
    assert (row.key_id, row.value_digest) == ("k2", "new")


def test_skipped_asset_carries_findings_forward(store):
    source = store.ensure_source("share", "fs")
    _, lease = start(store, source)
    store.record_asset(lease, asset(), [finding()])
    store.record_asset(lease, asset(), None)  # not re-read this run
    assert len(store.findings_for_source(source)) == 1


def test_finding_without_fingerprint_is_rejected(store):
    source = store.ensure_source("share", "fs")
    _, lease = start(store, source)
    item = finding().model_copy(update={"fingerprint": None})
    with pytest.raises(StoreError) as error:
        store.record_asset(lease, asset(), [item])
    assert error.value.code == "finding_without_fingerprint"


# --- alert outbox --------------------------------------------------------------------


def _with_event(store):
    source = store.ensure_source("share", "fs")
    _, lease = start(store, source)
    store.record_asset(lease, asset(), [finding()], events=[("new_findings", {"count": 1})])
    return lease


def test_event_is_committed_with_findings_and_sent_once(store):
    _with_event(store)
    claimed = store.claim_events(claim_ttl_ms=60_000)
    assert [event.kind for event in claimed] == ["new_findings"]
    assert store.claim_events(claim_ttl_ms=60_000) == []  # already claimed
    assert store.ack_event(claimed[0])
    assert store.event_counts() == {"sent": 1}


def test_crash_after_claim_is_reclaimed_after_ttl(store, clock):
    """gap eng D5: a claimer that dies does not strand the event."""
    _with_event(store)
    first = store.claim_events(claim_ttl_ms=1000)
    clock.now += 1001
    second = store.claim_events(claim_ttl_ms=1000)
    assert [event.id for event in second] == [first[0].id]
    assert second[0].token != first[0].token
    assert not store.ack_event(first[0])  # stale claimer cannot ack
    assert store.ack_event(second[0])


def test_failed_delivery_returns_to_pending_with_attempts(store):
    _with_event(store)
    event = store.claim_events(claim_ttl_ms=60_000)[0]
    assert store.release_event(event)
    again = store.claim_events(claim_ttl_ms=60_000)[0]
    assert again.attempts == 1


def test_superseded_run_cannot_enqueue(store, clock):
    source = store.ensure_source("share", "fs")
    _, old = start(store, source, stale_after=1000)
    clock.now += 1001
    start(store, source, stale_after=1000)
    with pytest.raises(LeaseLost):
        store.enqueue_event(old, "run_partial", {})
    assert store.event_counts() == {}


# Regression: every SQLite read began with BEGIN IMMEDIATE, so API reads waited for
# the worker's write lock and failed with "database is locked" (500) while it
# saved a large batch. Found by /review + /qa on 2026-11-14 (PR #1).
def _short_timeout(url: str) -> Store:
    store = Store(url)
    store.engine.dispose()
    store.engine = store_mod.create_store_engine(url, busy_timeout_ms=200)
    return store


def test_sqlite_reads_never_wait_for_a_writer(tmp_path):
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    writer, reader = Store(url), _short_timeout(url)
    try:
        writer.create_draft_scan("one", "alex", retention_days=7)
        with writer.engine.begin() as conn:  # the worker, mid-batch
            conn.execute(store_mod.scans.update().values(name="renamed"))
            assert [s["name"] for s in reader.list_scans()] == ["one"]  # last commit
    finally:
        writer.close()
        reader.close()


def test_sqlite_writes_still_serialise(tmp_path):
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    first, second = Store(url), _short_timeout(url)
    try:
        with first.engine.begin() as conn:
            conn.execute(store_mod.scans.delete())
            with pytest.raises(sa.exc.OperationalError):  # a second writer still waits
                second.create_draft_scan("two", "alex", retention_days=7)
    finally:
        first.close()
        second.close()


# --- suppressions and diff (gap T13; gap A3, A4, E5, O6) -------------------------------


def _recorded(store, *items, name="share", kind="fs"):
    source = store.ensure_source(name, kind)
    run_id, lease = start(store, source)
    result = store.record_asset(lease, asset(), list(items) or [finding()])
    return source, run_id, lease, result["new_finding_ids"]


def test_suppression_is_idempotent_and_keeps_its_history(store, clock):
    _, _, _, [finding_id] = _recorded(store)
    first = store.suppress_finding(finding_id, "test data", "asha")
    clock.now += 5
    again = store.suppress_finding(finding_id, "other words", "ravi")  # double submit
    assert again == first and first["actor"] == "asha"

    store.lift_suppression(finding_id, "ravi")
    with pytest.raises(StoreError) as error:
        store.lift_suppression(finding_id, "ravi")
    assert error.value.code == "suppression_not_found"
    assert [(event.action, event.actor) for event in store.suppression_history(finding_id)] == [
        ("suppress", "asha"), ("lift", "ravi")]


# Regression (TODOS, 2026-11-16 /review of PR #2): two reviewers suppressing the same
# finding at once both passed the "already suppressed?" check; the second insert hit
# the key and returned a 500.
def test_two_reviewers_suppressing_at_once_both_get_the_first_suppression(store, url, clock):
    if url.startswith("sqlite"):
        pytest.skip("SQLite writers are serialized (BEGIN IMMEDIATE): no race to lose")
    _, _, _, [finding_id] = _recorded(store)
    other = Store(url, clock=clock)
    pending = [True]

    def the_other_reviewer_commits_first(conn, cursor, statement, *rest):
        # Just before this reviewer's insert, after any check it made.
        if pending and statement.lstrip().upper().startswith("INSERT INTO SUPPRESSIONS "):
            pending.clear()
            other.suppress_finding(finding_id, "seen first", "ravi")

    sa.event.listen(store.engine, "before_cursor_execute", the_other_reviewer_commits_first)
    result = store.suppress_finding(finding_id, "test data", "asha")
    other.close()
    assert (result["actor"], result["reason"]) == ("ravi", "seen first")
    assert [(e.action, e.actor) for e in store.suppression_history(finding_id)] == [
        ("suppress", "ravi")]


def test_only_findings_of_scheduled_sources_can_be_suppressed(store):
    with pytest.raises(StoreError) as error:
        store.suppress_finding("no-such-finding", "reason", "asha")
    assert error.value.code == "finding_not_found"

    # Upload scans are reviewed through their own decisions.
    _, _, _, [upload_finding] = _recorded(store, name="upload:1", kind="upload")
    with pytest.raises(StoreError) as error:
        store.suppress_finding(upload_finding, "reason", "asha")
    assert error.value.code == "finding_not_found"


def test_new_findings_leave_out_suppressed_ones(store):
    _, run_id, _, ids = _recorded(store, finding(digest="d1"), finding(digest="d2"))
    assert [(row.entity, row.count) for row in store.new_findings(run_id)] == [("EMAIL", 2)]
    store.suppress_finding(ids[0], "reason", "asha")
    assert [(row.entity, row.count) for row in store.new_findings(run_id)] == [("EMAIL", 1)]
    store.suppress_finding(ids[1], "reason", "asha")
    assert store.new_findings(run_id) == []


def test_suppression_follows_its_value_across_key_rotation(store):
    """gap O6: two values in one place, one suppressed. After rotation exactly
    that one is still suppressed, and neither is a new finding."""
    source, _, lease, ids = _recorded(store, finding(digest="a-old"), finding(digest="b-old"))
    store.suppress_finding(ids[0], "reason", "asha")
    result = store.record_asset(lease, asset(), [
        finding(digest="a-new", key_id="k2", retired={"k1": "a-old"}),
        finding(digest="b-new", key_id="k2", retired={"k1": "b-old"}),
    ])
    assert result["new_finding_ids"] == []
    assert {row.value_digest: row.suppressed_by for row in store.findings_for_source(source)} == {
        "a-new": "asha", "b-new": None}


def test_event_closed_as_suppressed_is_not_pending(store):
    lease = _with_event(store)
    [event] = store.claim_events(claim_ttl_ms=60_000)
    assert store.ack_event(event, "suppressed")
    assert store.event_counts() == {"suppressed": 1}
    assert store.pending_event_count(lease.source_id) == 0


def test_only_a_run_that_listed_assets_makes_an_asset_unlisted(store, clock):
    """gap A4: an unreachable source (failed run) must not make assets look gone."""
    source = store.ensure_source("share", "fs")
    _, lease = start(store, source)
    store.record_asset(lease, asset("a.csv"), [finding()])
    store.record_asset(lease, asset("b.csv"), [finding()])
    assert store.unlisted_asset_ids(source) == set()  # no finished run yet
    store.finish_run(lease, "completed", {})
    assert store.unlisted_asset_ids(source) == set()

    clock.now += 10
    _, lease = start(store, source)
    store.record_asset(lease, asset("a.csv"), None)  # b.csv is no longer listed
    store.finish_run(lease, "partial", {})
    gone = {store.asset_state(source, "b.csv").id}
    assert store.unlisted_asset_ids(source) == gone

    clock.now += 10
    _, lease = start(store, source)
    store.finish_run(lease, "failed", {}, error_code="source_unreachable")
    assert store.unlisted_asset_ids(source) == gone  # a.csv is not gone


def test_a_read_in_parts_begun_again_in_its_run_retires_what_only_the_first_attempt_saw(store):
    """gap T114, T115: a ledger task claimed again after its worker died reads its table from the
    first part, in the same run. What only the first attempt's parts found is not detected once
    the read is whole; what the second attempt sees again is current."""
    from pii_app.jobs.diff import finding_status

    source_id = store.ensure_source("db", "sql")
    old_run, old = start(store, source_id)
    store.record_asset(old, asset("t"), [finding("before"), finding("kept")])
    store.finish_run(old, "completed", {})
    run_id, lease = start(store, source_id)

    def part(number, last, found):
        record = AssetRecord(locator="t", asset_digest="sz:1", scan_config_hash="c",
                             coverage="full" if last else f"reading:{number}/2",
                             tier="CONFIDENTIAL", metadata={"read_in_parts": number})
        store.record_asset(lease, record, found)

    part(1, False, [finding("before"), finding("attempt-only")])  # the worker died after this
    part(1, False, [finding("kept")])  # the task claimed again: from its first part
    part(2, True, [])
    [held] = store.assets_for_source(source_id)
    with store.engine.connect() as conn:
        rows = conn.execute(sa.select(store_mod.findings)
                            .where(store_mod.findings.c.asset_id == held.id)).all()
    status = {r.value_digest: finding_status(r, held, set()) for r in rows}
    assert status == {"before": "not_detected", "attempt-only": "not_detected", "kept": "current"}
    assert {r.value_digest: r.last_seen_run_id for r in rows if r.value_digest != "kept"} == {
        "before": old_run, "attempt-only": store_mod.RESTARTED_READ}
