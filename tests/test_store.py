"""Store: migrations, run leases with fencing, finding upserts and the alert
outbox (Wave 0, T3 + eng D2/D4/D5/D6).

Runs on SQLite always, and on Postgres when PII_TEST_POSTGRES_URL points at a
disposable test database (its tables are dropped).
"""

import os
import threading

import pytest
import sqlalchemy as sa

from pii_app import store as store_mod
from pii_app.schema import Anchor, Fingerprint, StoredFinding
from pii_app.store import AssetRecord, LeaseLost, Store, StoreError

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
        for table in ("workers", "redaction_files", "redaction_runs", "approval_items",
                      "approvals", "type_decisions", "occurrences", "scan_files", "scans",
                      "alert_events", "findings", "assets", "runs", "leases", "sources",
                      "alembic_version"):
            conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table} CASCADE")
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


def finding(digest="d1", key_id="k1", retired=None, path="csv/email", detector="rules"):
    return StoredFinding(
        segment_id="s1", start=0, end=5, entity="EMAIL", detector=detector,
        id="x", anchor=Anchor(path="csv/row/2"), internal_label="CONFIDENTIAL",
        mappings=[], structural_path=path,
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


def test_migration_matches_table_definitions(store):
    from alembic.autogenerate import compare_metadata
    from alembic.runtime.migration import MigrationContext

    with store.engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), store_mod.metadata)
    assert diff == []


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
    """Eng D4: a run that stalls past the timeout and resumes is fenced out."""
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


def test_second_detector_on_same_value_is_not_new(store):
    source = store.ensure_source("share", "fs")
    _, lease = start(store, source)
    store.record_asset(lease, asset(), [finding(detector="rules")])
    result = store.record_asset(lease, asset(), [finding(detector="model")])
    assert result["new_finding_ids"] == []
    assert store.findings_for_source(source)[0].detectors == ["model", "rules"]


def test_rotation_rewrites_old_key_rows_without_new_findings(store):
    """Eng D6: after rotation the same value matches via its retired digest."""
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
    """Eng D5: a claimer that dies does not strand the event."""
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
