"""Ledger runs on PostgreSQL (gap T114; the scale plan's S4b): `privacy-scan run --ledger` queues a
run as a discovery task, `python -m pii_app.worker --role all` lists it into read tasks, reads them
and finishes the run, and the run finds exactly what run_job finds on the same files. Runs only
when PII_TEST_POSTGRES_URL points at a disposable test database (its tables are dropped). Invented
names only."""

import json
import os
from dataclasses import replace

import pytest
import sqlalchemy as sa

from pii_app.audit.keys import KeyRing, LedgerKey
from pii_app.connectors.base import AssetRef
from pii_app.connectors.partition import PartitionChunk, PartitionPlan, PartitionSpec
from pii_app.connectors.sap_contract import S4HANA_ODATA_V2
from pii_app.connectors.sql import rows_result
from pii_app.jobs import ledger
from pii_app.jobs.jobs import Job, JobConfigError, RunnerConfig, run_job
from pii_app.jobs.tasks import object_key
from pii_app.pipeline import Pipeline
from pii_app.schema import RecordIdentity
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store, StoreError

URL = os.getenv("PII_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not URL, reason="PII_TEST_POSTGRES_URL not set")
KEY = LedgerKey(b"l" * 32)
KEYRING = KeyRing("k1", {"k1": b"k" * 32})
SETTINGS = Settings(provider="none", ocr=False)
CONFIG = RunnerConfig(60, 120, 300)


class Clock:
    def __init__(self, now=1_000_000):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def store():
    engine = sa.create_engine(URL)
    with engine.begin() as conn:
        existing = sa.MetaData()
        existing.reflect(bind=conn)
        existing.drop_all(bind=conn)
    engine.dispose()
    store_mod.migrate(URL)
    opened = Store(URL, clock=Clock())
    yield opened
    opened.close()


@pytest.fixture
def share(tmp_path):
    root = tmp_path / "share"
    (root / "HR").mkdir(parents=True)
    (root / "notes.txt").write_text("Write to asha.rao@example.com or call +1 415 555 0134\n")
    (root / "people.csv").write_text("name,email\nRavi Kumar,ravi@example.org\n")
    (root / "HR" / "staff.txt").write_text("SSN 123-45-6789 for Lena Ortiz\n")
    (root / "empty.txt").write_text("nothing personal here\n")
    return root


def job(name, root, **extra):
    return Job.model_validate({"version": 1, "name": name,
                               "source": {"kind": "fs", "root": str(root)}, **extra})


def worker(store, name="w1", **kwargs):
    return ledger.LedgerWorker(store, Pipeline(), KEYRING, SETTINGS, KEY, name=name,
                               config=CONFIG, **kwargs)


def drain(*workers, limit=200):
    for _ in range(limit):
        if not any(w.step() for w in workers):
            return
    raise AssertionError("the ledger never went quiet")


def start(store, job_, key=KEY):
    return ledger.start_ledger_run(job_, store=store, pipeline=Pipeline(), keyring=KEYRING,
                                   settings=SETTINGS, config=CONFIG, ledger_key=key)


def found(store, name):
    source_id = store.ensure_source(name, "fs")
    with store.engine.connect() as conn:
        objects = {(r.locator, r.coverage, r.tier) for r in conn.execute(
            sa.select(store_mod.assets).where(store_mod.assets.c.source_id == source_id))}
        values = {(r.locator, r.structural_path, r.entity, r.value_digest) for r in conn.execute(
            sa.select(store_mod.assets.c.locator, store_mod.findings.c.structural_path,
                      store_mod.findings.c.entity, store_mod.findings.c.value_digest)
            .join(store_mod.findings, store_mod.findings.c.asset_id == store_mod.assets.c.id)
            .where(store_mod.assets.c.source_id == source_id))}
    return objects, values


def latest(store, name):
    return store.latest_run(store.ensure_source(name, "fs"), ("completed", "partial"))


def test_a_snapshot_partition_plan_is_read_staged_and_published_by_ledger_workers(
        store, share, monkeypatch):
    consistency_id = "f" * 64
    records = [f"person{index}@example.test" for index in range(4)]

    class PartitionedSource:
        kind = "fs"
        mode = "full"
        sap_capabilities = replace(S4HANA_ODATA_V2, partitioning="stable_key_ranges",
                                   consistent_snapshot=True)

        def list_assets(self):
            yield AssetRef("SAP/CRM/CONTACT", "CONTACT", "asset-digest",
                           {"kind": "table", "column_names": ["Email"]})

        def plan_partitions(self, _ref):
            return PartitionPlan("mock-plan-v1", consistency_id, (
                PartitionSpec("a" * 64, {"start": 0, "stop": 2}),
                PartitionSpec("b" * 64, {"start": 2, "stop": 4}),
            ), complete_enumeration=True, disjoint=True, snapshot_consistent=True)

        def read_partition(self, _ref, descriptor, checkpoint):
            assert checkpoint is None
            start, stop = descriptor["start"], descriptor["stop"]
            rows = [(value,) for value in records[start:stop]]
            identities = [RecordIdentity(key_id=KEYRING.active,
                                         digest=KEYRING.mac("test-row", str(index)))
                          for index in range(start, stop)]
            docs, _coverage, metadata = rows_result(
                [("Email", "VARCHAR")], rows, len(rows), False, "full", {}, mask=lambda x: x,
                retention_rules=[], now_ms=0, record_identities=identities)
            yield PartitionChunk(tuple(docs), f"cursor-{stop}", consistency_id,
                                 complete=True,
                                 coverage={"read": len(rows), "complete": True},
                                 table_profile=metadata["column_profile"])

    source = PartitionedSource()
    monkeypatch.setattr(ledger, "build_connector", lambda _job, _keyring: source)
    queued = ledger.start_ledger_run(job("snapshot-partitioned", share), store=store,
                                     pipeline=Pipeline(), keyring=KEYRING, settings=SETTINGS,
                                     config=CONFIG, ledger_key=KEY)
    run_worker = worker(store)
    assert run_worker.step()  # discovery
    assert run_worker.step()  # admission, read, and publish the partitions
    assert run_worker.step()  # second partition commits
    assert run_worker.step()  # run settles after atomic publication
    completed = store.run(queued.run_id)
    assert completed.status == "completed"
    assert completed.summary["assets"]["scanned"] == 1
    assert completed.summary["new_findings"] == 4
    source_id = store.source_id("snapshot-partitioned")
    assets = store.assets_for_source(source_id)
    assert len(assets) == 1
    assert assets[0].coverage == "full"
    assert assets[0].asset_metadata["snapshot_consistent"] is True
    findings = [finding for finding in store.findings_for_source(source_id)
                if finding.entity == "EMAIL"]
    assert len(findings) == 4
    assert len({finding.record_identity_digest for finding in findings}) == 4
    with store.engine.connect() as conn:
        plans = conn.execute(sa.select(store_mod.partition_plans.c.publication_status,
                                       store_mod.partition_plans.c.expected_parts)
                             .where(store_mod.partition_plans.c.run_id == queued.run_id)).all()
    assert [(plan.publication_status, plan.expected_parts) for plan in plans] == [
        ("published", 2)]


def test_a_partition_worker_resumes_from_its_sealed_checkpoint(store, share, monkeypatch):
    consistency_id = "e" * 64
    records = ["first@example.test", "second@example.test"]
    calls = []

    class PartitionedSource:
        kind = "fs"
        mode = "full"
        sap_capabilities = replace(S4HANA_ODATA_V2, partitioning="stable_key_ranges",
                                   consistent_snapshot=True)

        def list_assets(self):
            yield AssetRef("SAP/CRM/CONTACT", "CONTACT", "asset-digest",
                           {"kind": "table", "column_names": ["Email"]})

        def plan_partitions(self, _ref):
            return PartitionPlan("mock-resume-v1", consistency_id,
                                 (PartitionSpec("c" * 64, {"scope": "all"}),),
                                 complete_enumeration=True, disjoint=True,
                                 snapshot_consistent=True)

        def read_partition(self, _ref, _descriptor, checkpoint):
            calls.append(checkpoint)
            if checkpoint is None:
                docs, _coverage, _metadata = rows_result(
                    [("Email", "VARCHAR")], [(records[0],)], 1, False, "full", {},
                    mask=lambda x: x, retention_rules=[], now_ms=0,
                    record_identities=[RecordIdentity(
                        key_id=KEYRING.active, digest=KEYRING.mac("test-row", "0"))])
                yield PartitionChunk(tuple(docs), "cursor-1", consistency_id)
                raise RuntimeError("synthetic worker loss after committed page")
            assert checkpoint == "cursor-1"
            docs, _coverage, metadata = rows_result(
                [("Email", "VARCHAR")], [(records[1],)], 1, False, "full", {},
                mask=lambda x: x, retention_rules=[], now_ms=0,
                record_identities=[RecordIdentity(
                    key_id=KEYRING.active, digest=KEYRING.mac("test-row", "1"))])
            yield PartitionChunk(tuple(docs), "cursor-2", consistency_id, complete=True,
                                 coverage={"read": 2, "complete": True},
                                 table_profile=metadata["column_profile"])

    source = PartitionedSource()
    monkeypatch.setattr(ledger, "build_connector", lambda _job, _keyring: source)
    queued = ledger.start_ledger_run(job("snapshot-partition-resume", share), store=store,
                                     pipeline=Pipeline(), keyring=KEYRING, settings=SETTINGS,
                                     config=CONFIG, ledger_key=KEY)
    run_worker = worker(store)
    assert run_worker.step()  # discovery
    assert run_worker.step()  # admission and first page
    assert calls == [None]
    store.clock.now += int(CONFIG.stale_after_seconds * 1000) + 1
    assert run_worker.step()  # reclaim from the sealed cursor and publish
    assert run_worker.step()  # settle the run
    assert calls == [None, "cursor-1"]
    assert store.run(queued.run_id).status == "completed"
    assert len(store.assets_for_source(store.source_id("snapshot-partition-resume"))) == 1
    findings = [finding for finding in store.findings_for_source(
        store.source_id("snapshot-partition-resume")) if finding.entity == "EMAIL"]
    assert len(findings) == 2


def test_a_partition_worker_pauses_at_a_page_boundary_and_resumes(store, share, monkeypatch):
    consistency_id = "d" * 64
    calls = []
    run_id = None

    class PartitionedSource:
        kind = "fs"
        mode = "full"
        sap_capabilities = replace(S4HANA_ODATA_V2, partitioning="stable_key_ranges",
                                   consistent_snapshot=True)

        def list_assets(self):
            yield AssetRef("SAP/CRM/CONTACT", "CONTACT", "asset-digest",
                           {"kind": "table", "column_names": ["Email"]})

        def plan_partitions(self, _ref):
            return PartitionPlan("mock-pause-v1", consistency_id,
                                 (PartitionSpec("d" * 64, {"scope": "all"}),),
                                 complete_enumeration=True, disjoint=True,
                                 snapshot_consistent=True)

        def read_partition(self, _ref, _descriptor, checkpoint):
            calls.append(checkpoint)
            index = 0 if checkpoint is None else 1
            email = f"resume{index}@example.test"
            docs, _coverage, metadata = rows_result(
                [("Email", "VARCHAR")], [(email,)], 1, False, "full", {},
                mask=lambda x: x, retention_rules=[], now_ms=0,
                record_identities=[RecordIdentity(
                    key_id=KEYRING.active, digest=KEYRING.mac("test-row", str(index)))])
            if checkpoint is None:
                yield PartitionChunk(tuple(docs), "cursor-1", consistency_id)
                store.control_run(run_id, "pause", "operator")
                next_docs, _coverage, next_metadata = rows_result(
                    [("Email", "VARCHAR")], [("resume1@example.test",)], 1, False,
                    "full", {}, mask=lambda x: x, retention_rules=[], now_ms=0,
                    record_identities=[RecordIdentity(
                        key_id=KEYRING.active, digest=KEYRING.mac("test-row", "1"))])
                yield PartitionChunk(tuple(next_docs), "cursor-2", consistency_id,
                                     complete=True, coverage={"read": 2, "complete": True},
                                     table_profile=next_metadata["column_profile"])
            else:
                assert checkpoint == "cursor-1"
                yield PartitionChunk(tuple(docs), "cursor-2", consistency_id,
                                     complete=True, coverage={"read": 2, "complete": True},
                                     table_profile=metadata["column_profile"])

    source = PartitionedSource()
    monkeypatch.setattr(ledger, "build_connector", lambda _job, _keyring: source)
    queued = ledger.start_ledger_run(job("snapshot-partition-pause", share), store=store,
                                     pipeline=Pipeline(), keyring=KEYRING, settings=SETTINGS,
                                     config=CONFIG, ledger_key=KEY)
    run_id = queued.run_id
    run_worker = worker(store)
    assert run_worker.step()  # discovery
    assert run_worker.step()  # first page requests pause; second page is not consumed
    assert run_worker.step()  # pause settles with the partition queued
    assert store.run(queued.run_id).status == "paused"
    assert store.partition_counts(queued.run_id, object_key(KEY, queued.run_id,
        "SAP/CRM/CONTACT"), "mock-pause-v1") == {"ready": 1, "expected": 1}
    assert store.control_run(queued.run_id, "resume", "operator") == "resumed"
    assert run_worker.step()  # resumes from the last committed cursor
    assert run_worker.step()  # publish and complete
    assert calls == [None, "cursor-1"]
    assert store.run(queued.run_id).summary["assets"]["scanned"] == 1


def test_a_ledger_run_finds_exactly_what_a_run_finds(store, share):
    direct = run_job(job("direct", share), store=store, pipeline=Pipeline(), keyring=KEYRING,
                     settings=SETTINGS, config=CONFIG)
    queued = start(store, job("queued", share))
    assert queued.status == "queued"
    drain(worker(store, "w1"), worker(store, "w2"))
    run = latest(store, "queued")
    assert run is not None and run.id == queued.run_id and run.status == "completed"
    assert run.summary["assets"] == direct.summary["assets"]
    assert run.summary["failures"] == {} and run.summary["new_findings"] > 0
    assert found(store, "queued") == found(store, "direct")
    assert store.task_counts(queued.run_id)["done"] == 5  # the discovery and four files


def test_a_ledger_run_counts_what_its_listing_skipped_as_a_run_does(store, share):
    """gap T134 (infra T12, R30): the connector's counters (a link and a type it does not read)
    are in the ledger run's summary as in run_job's, where before the ledger run dropped them."""
    (share / "tool.exe").write_bytes(b"MZ")
    (share / "link.txt").symlink_to(share / "notes.txt")
    direct = run_job(job("direct", share), store=store, pipeline=Pipeline(), keyring=KEYRING,
                     settings=SETTINGS, config=CONFIG)
    queued = start(store, job("queued", share))
    drain(worker(store, "w1"), worker(store, "w2"))
    run = run_row(store, queued.run_id)
    assert run.summary["connector"] == direct.summary["connector"]
    assert direct.summary["connector"]["skipped_unsupported"] == 1
    assert direct.summary["connector"]["skipped_symlink"] == 1


def test_an_unchanged_source_is_skipped_on_the_next_ledger_run(store, share):
    start(store, job("queued", share))
    drain(worker(store))
    store.clock.now += 60_000
    second = start(store, job("queued", share))
    drain(worker(store))
    run = latest(store, "queued")
    assert run.id == second.run_id and run.summary["assets"] == {"skipped_unchanged": 4}


def test_a_discovery_that_dies_lists_again_without_a_second_task(store, share, monkeypatch):
    queued = start(store, job("queued", share))
    real = ledger.LedgerWorker._discover
    calls = []

    def dies_once(self, claim, context):
        calls.append(1)
        if len(calls) == 1:
            raise KeyboardInterrupt  # the worker process is killed mid-discovery
        return real(self, claim, context)

    monkeypatch.setattr(ledger.LedgerWorker, "_discover", dies_once)
    with pytest.raises(KeyboardInterrupt):
        worker(store).step()
    store.clock.now += 121_000  # past the claim's stale time (RunnerConfig: 120 s)
    store.heartbeat(store_mod.Lease(*_run_lease(store, queued.run_id)))  # the run lives on
    drain(worker(store, "w2"))
    assert latest(store, "queued").status == "completed"
    assert store.task_counts(queued.run_id)["done"] == 5


def _run_lease(store, run_id):
    with store.engine.connect() as conn:
        row = conn.execute(sa.select(store_mod.runs.c.source_id, store_mod.runs.c.lease_generation)
                           .where(store_mod.runs.c.id == run_id)).one()
    return row.source_id, run_id, row.lease_generation


def test_a_file_that_cannot_be_read_makes_the_run_partial(store, share, monkeypatch):
    from pii_app.connectors.fs import FsConnector

    real = FsConnector.read

    def read(self, ref):
        if ref.filename == "people.csv":
            from pii_app.connectors.base import AssetReadError
            raise AssetReadError("asset_unreadable")
        return real(self, ref)

    monkeypatch.setattr(FsConnector, "read", read)
    start(store, job("queued", share))
    drain(worker(store))
    run = latest(store, "queued")
    assert run.status == "partial" and run.summary["failures"] == {"asset_unreadable": 1}


# sap R9: a ValueError in an ordinary read is task_crashed and retried too, never the SAP
# partition plan's code (it used to fail the object at once as sap_partition_plan_invalid)
@pytest.mark.parametrize("error", [RuntimeError("a bug"), ValueError("not json")])
def test_an_object_whose_read_crashes_fails_and_the_worker_lives(store, share, monkeypatch,
                                                                 error):
    """gap T114: an error no one expected (a connector's bug) fails that task, tried again up to
    its attempts, never the worker: one object would otherwise end every worker that claims it."""
    from pii_app.connectors.fs import FsConnector

    real = FsConnector.read

    def read(self, ref):
        if ref.filename == "people.csv":
            raise error
        return real(self, ref)

    monkeypatch.setattr(FsConnector, "read", read)
    queued = start(store, job("queued", share))
    w = worker(store)
    for _ in range(3):
        drain(w)
        store.clock.now += ledger.CRASH_RETRY_MS
    crashed = [t for t in task_rows(store, queued.run_id, "read") if t.error_code]
    assert [(t.status, t.error_code, t.attempts) for t in crashed] == [
        ("failed", "task_crashed", 3)]
    run = latest(store, "queued")
    assert run.status == "partial" and run.summary["failures"] == {"task_crashed": 1}


def test_a_heartbeat_outlives_a_database_blip():
    """gap T114: a heartbeat that fails on the database beats again; only a lost claim ends it."""
    from pii_app.store.store import LeaseLost

    calls = []

    class Flaky:
        def heartbeat_task(self, claim):
            calls.append(claim)
            if len(calls) == 1:
                raise sa.exc.OperationalError("SELECT 1", {}, Exception("dropped"))
            raise LeaseLost()

    beat = ledger._Beat(Flaky(), "claim", 0.01)
    beat.start()
    beat.join(timeout=5)
    assert not beat.is_alive() and len(calls) == 2


def test_a_listing_that_fails_fails_the_run(store, tmp_path):
    queued = start(store, job("gone", tmp_path / "missing"))
    drain(worker(store))
    with store.engine.connect() as conn:
        row = conn.execute(sa.select(store_mod.runs).where(
            store_mod.runs.c.id == queued.run_id)).one()
    assert (row.status, row.error_code) == ("failed", "source_root_missing")


def test_a_worker_with_other_detection_settings_hands_the_task_back(store, share):
    """gap T114: a worker reading with other settings (a rolling upgrade) reads nothing: its
    findings would not compare. It hands the task back, unattempted, for a worker that reads as
    the run does, which then does it."""
    queued = start(store, job("queued", share))
    other = ledger.LedgerWorker(store, Pipeline(), KEYRING, Settings(provider="none", ocr=True),
                                KEY, name="w-ocr", config=CONFIG)
    drain(other)
    [discovery] = task_rows(store, queued.run_id, "discover")
    assert (discovery.status, discovery.error_code, discovery.attempts, discovery.deferrals) == (
        "ready", "ledger_config_mismatch", 0, 1)
    store.clock.now += ledger.MISMATCH_WAIT_MS
    drain(worker(store))
    assert latest(store, "queued").status == "completed"


def test_a_task_no_matching_worker_takes_fails_after_its_hand_backs(store, share, monkeypatch):
    monkeypatch.setattr(ledger, "MAX_DEFERRALS", 2)
    queued = start(store, job("queued", share))
    other = ledger.LedgerWorker(store, Pipeline(), KEYRING, Settings(provider="none", ocr=True),
                                KEY, name="w-ocr", config=CONFIG)
    for _ in range(3):
        drain(other)
        store.clock.now += ledger.MISMATCH_WAIT_MS
    [discovery] = task_rows(store, queued.run_id, "discover")
    assert (discovery.status, discovery.error_code) == ("failed", "ledger_config_mismatch")


def test_a_worker_with_another_key_ring_hands_the_task_back(store, share):
    """gap T114: locators are masked and values fingerprinted under the run's key; a worker
    whose active key differs (a rotation not yet everywhere) reads nothing of it."""
    queued = start(store, job("queued", share))
    rotated = ledger.LedgerWorker(store, Pipeline(), KeyRing("k2", {"k2": b"m" * 32}), SETTINGS,
                                  KEY, name="w-k2", config=CONFIG)
    drain(rotated)
    [discovery] = task_rows(store, queued.run_id, "discover")
    assert (discovery.status, discovery.error_code) == ("ready", "ledger_config_mismatch")
    assert store.task_counts(queued.run_id)["done"] == 0


def test_a_watch_job_is_read_by_a_ledger_run_as_any_job(store, share):
    # gap T129: the watch is `serve`'s; the ledger run is the job's full run
    queued = start(store, job("queued", share, interval_minutes=15, watch=True))
    drain(worker(store))
    run = latest(store, "queued")
    assert run.id == queued.run_id and run.status == "completed"


def test_a_ledger_run_needs_postgres_and_a_key(store, share, tmp_path):
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    sqlite = Store(url)
    with pytest.raises(StoreError) as error:
        start(sqlite, job("queued", share))
    assert error.value.code == "ledger_needs_postgres"
    sqlite.close()
    with pytest.raises(JobConfigError) as missing:
        start(store, job("queued", share), key=None)
    assert missing.value.code == "ledger_key_not_configured"


def test_source_errors_never_leak_a_path(store, tmp_path):
    root = tmp_path / "secret-asha-rao"
    queued = start(store, job("gone", root))
    drain(worker(store))
    with store.engine.connect() as conn:
        dumped = " ".join(str(v) for row in conn.execute(
            sa.select(store_mod.tasks).where(store_mod.tasks.c.run_id == queued.run_id)).all()
            for v in row)
    assert "asha" not in dumped


def test_a_table_read_in_parts_is_one_task_done_with_its_last_part(store, tmp_path, monkeypatch):
    import pii_app.connectors.sql as sql_mod  # gap T115

    url = f"sqlite:///{tmp_path / 'source.db'}"
    engine = sa.create_engine(url)
    meta = sa.MetaData()
    people = sa.Table("people", meta, sa.Column("id", sa.Integer, primary_key=True),
                      sa.Column("email", sa.String(60)), sa.Column("note", sa.String(60)))
    meta.create_all(engine)
    with engine.begin() as conn:
        conn.execute(people.insert(), [{"id": i, "email": f"user{i}@example.com",
                                        "note": "SSN 123-45-6789" if i % 7 == 0 else "none"}
                                       for i in range(1, 61)])
    engine.dispose()
    secret = tmp_path / "db.url"
    secret.write_text(url)

    def sql_job(name):
        return Job.model_validate({"version": 1, "name": name, "source": {
            "kind": "sql", "url_secret": str(secret), "mode": "full"}})

    monkeypatch.setattr(sql_mod, "MAX_CELLS", 33)  # 3 text columns and the header: 10 rows a part
    direct = run_job(sql_job("direct"), store=store, pipeline=Pipeline(), keyring=KEYRING,
                     settings=SETTINGS, config=CONFIG)
    queued = start(store, sql_job("queued"))
    drain(worker(store))
    run = store.latest_run(store.ensure_source("queued", "sql"), ("completed", "partial"))
    assert run.id == queued.run_id and run.status == "completed"
    assert store.task_counts(queued.run_id)["done"] == 2  # the discovery and the one table
    assert run.summary["new_findings"] == direct.summary["new_findings"] > 0

    def held(name):
        source_id = store.ensure_source(name, "sql")
        with store.engine.connect() as conn:
            rows = conn.execute(
                sa.select(store_mod.assets.c.coverage, store_mod.assets.c.tier,
                          store_mod.findings.c.structural_path, store_mod.findings.c.entity,
                          store_mod.findings.c.value_digest)
                .join(store_mod.findings, store_mod.findings.c.asset_id == store_mod.assets.c.id)
                .where(store_mod.assets.c.source_id == source_id)).all()
        return {tuple(r) for r in rows}

    assert held("queued") == held("direct")
    assert {coverage for coverage, *_ in held("queued")} == {"full"}


# gap T117 (the scale plan's S9a): a task whose provider asks for longer than is slept waits in the
# ledger until the time, holding no worker, and is done then; a listing too. FsConnector stands in
# for a SaaS connector: its read asks the run's budget as the HTTPS client does.
def throttling(monkeypatch, state, method="read"):
    from pii_app.connectors import budget
    from pii_app.connectors.base import AssetReadError, SourceError
    from pii_app.connectors.fs import FsConnector

    real = getattr(FsConnector, method)

    def told():
        try:
            budget.current().told("api.example", 300)  # Retry-After: 300
        except budget.Deferred:
            return True
        return False

    def read(self, ref):
        if state["on"] and ref.filename == "people.csv" and told():
            raise AssetReadError("throttled")
        return real(self, ref)

    def list_assets(self):
        if state["on"] and told():
            raise SourceError("fs_throttled")
        yield from real(self)

    monkeypatch.setattr(FsConnector, method, read if method == "read" else list_assets)


def task_rows(store, run_id, kind):
    with store.engine.connect() as conn:
        return conn.execute(sa.select(store_mod.tasks).where(store_mod.tasks.c.run_id == run_id)
                            .where(store_mod.tasks.c.kind == kind)).all()


def test_a_throttled_object_waits_in_the_ledger_and_is_read_after(store, share, monkeypatch):
    state = {"on": True}
    throttling(monkeypatch, state)
    queued = start(store, job("queued", share))
    drain(worker(store))
    waiting = [r for r in task_rows(store, queued.run_id, "read") if r.status == "ready"]
    assert len(waiting) == 1 and waiting[0].not_before_ms == store.clock.now + 300_000
    assert (waiting[0].deferrals, waiting[0].attempts, waiting[0].error_code) == (1, 0, "throttled")
    assert latest(store, "queued") is None  # still running: nothing waits on a worker
    state["on"] = False
    store.clock.now += 301_000
    drain(worker(store, "w2"))
    run = latest(store, "queued")
    assert run.status == "completed" and run.summary["failures"] == {}
    assert run.summary["new_findings"] > 0


def test_an_object_whose_source_stays_away_fails_after_its_attempts(store, share, monkeypatch):
    """gap T114: a read whose source went away is tried again a minute later, each try an
    attempt; after max_attempts it fails, and the run ends instead of retrying for good."""
    from pii_app.connectors.base import SourceError
    from pii_app.connectors.fs import FsConnector

    real = FsConnector.read

    def read(self, ref):
        if ref.filename == "people.csv":
            raise SourceError("fs_unavailable")
        return real(self, ref)

    monkeypatch.setattr(FsConnector, "read", read)
    queued = start(store, job("queued", share))
    for _ in range(5):
        drain(worker(store))
        store.clock.now += 61_000
    [row] = [r for r in task_rows(store, queued.run_id, "read") if r.error_code == "fs_unavailable"]
    assert (row.status, row.attempts) == ("failed", 3)
    run = latest(store, "queued")
    assert run is not None and run.summary["failures"] == {"fs_unavailable": 1}


def test_an_object_whose_read_fails_for_good_is_failed_never_gone(store, share, monkeypatch):
    """gap T114: a read task that fails for good (its source away past its attempts, or its
    worker lost past them) records its object under the run as run_job does: failed, listed,
    its earlier findings kept; never asset_not_listed."""
    from pii_app.connectors.base import SourceError
    from pii_app.connectors.fs import FsConnector

    start(store, job("queued", share))
    drain(worker(store))
    real = FsConnector.read

    def read(self, ref):
        if ref.filename == "people.csv":
            raise SourceError("fs_unavailable")
        return real(self, ref)

    monkeypatch.setattr(FsConnector, "read", read)
    with open(share / "people.csv", "a") as handle:
        handle.write("\n")  # changed, so the next run reads it
    start(store, job("queued", share))
    for _ in range(5):
        drain(worker(store))
        store.clock.now += 61_000
    source_id = store.source_id("queued")
    people = [a for a in store.assets_for_source(source_id) if a.locator.endswith("people.csv")]
    assert [a.coverage for a in people] == ["failed:fs_unavailable"]
    assert people[0].id not in store.unlisted_asset_ids(source_id)
    held = [f for f in store.findings_for_source(source_id) if f.asset_id == people[0].id]
    assert held  # what the first run found there is kept


def test_an_object_still_throttled_after_the_last_deferral_is_recorded_throttled(
        store, share, monkeypatch):
    monkeypatch.setattr(ledger, "MAX_DEFERRALS", 2)
    throttling(monkeypatch, {"on": True})
    queued = start(store, job("queued", share))
    for _ in range(3):
        drain(worker(store))
        store.clock.now += 301_000
    run = latest(store, "queued")
    assert run.status == "partial" and run.summary["failures"] == {"throttled": 1}
    assert [r.deferrals for r in task_rows(store, queued.run_id, "read")
            if r.error_code == "throttled"] == [2]


def test_a_throttled_listing_waits_in_the_ledger_and_lists_after(store, share, monkeypatch):
    state = {"on": True}
    throttling(monkeypatch, state, "list_assets")
    queued = start(store, job("queued", share))
    drain(worker(store))
    (discover,) = task_rows(store, queued.run_id, "discover")
    assert (discover.status, discover.deferrals, discover.error_code) == ("ready", 1, "fs_throttled")
    state["on"] = False
    store.clock.now += 301_000
    drain(worker(store))
    run = latest(store, "queued")
    assert run.status == "completed" and store.task_counts(queued.run_id)["done"] == 5



def test_a_run_whose_tasks_all_wait_keeps_its_source_while_a_worker_lives(
        store, share, monkeypatch):
    # gap T127: nothing is claimed while the object waits, yet the run holds its source
    state = {"on": True}
    throttling(monkeypatch, state)
    queued = start(store, job("queued", share))
    w = worker(store)
    drain(w)
    for _ in range(2):
        store.clock.now += 100_000  # each step past the heartbeat interval, never past stale
        w.step()
    assert start(store, job("queued", share)).status == "skipped_locked"
    state["on"] = False
    store.clock.now += 101_000
    drain(w)
    run = latest(store, "queued")
    assert run.id == queued.run_id and run.status == "completed"


def test_a_waiting_run_with_no_worker_left_still_goes_stale(store, share, monkeypatch):
    throttling(monkeypatch, {"on": True})
    queued = start(store, job("queued", share))
    drain(worker(store))
    store.clock.now += CONFIG.stale_after_seconds * 1000 + 1  # no worker stepped meanwhile
    later = start(store, job("queued", share))
    assert later.status == "queued" and later.run_id != queued.run_id
    with store.engine.connect() as conn:
        status = conn.execute(sa.select(store_mod.runs.c.status)
                              .where(store_mod.runs.c.id == queued.run_id)).scalar()
    assert status == "abandoned"


def test_a_worker_counts_progress_now_and_then_and_lets_go_of_ended_runs(store, share,
                                                                         monkeypatch):
    """gap T114: a run's progress (a count over its tasks) is written at most every
    PROGRESS_SECONDS, not after every task; a run another worker ended is let go."""
    now = {"t": 1000.0}
    monkeypatch.setattr(ledger.time, "monotonic", lambda: now["t"])
    calls = []
    real = store.ledger_progress
    monkeypatch.setattr(store, "ledger_progress", lambda run_id: calls.append(run_id) or real(run_id))
    queued = start(store, job("queued", share))
    w = worker(store)
    w.step()  # the discovery (its pass writes progress, starting the interval)
    calls.clear()
    for _ in range(3):
        w.step()  # three reads within the interval: none writes progress
    assert calls == []
    other = worker(store, "w2")
    drain(other)  # another worker reads the rest and ends the run
    now["t"] += ledger.PROGRESS_SECONDS
    w.step()
    assert queued.run_id not in w._contexts


def test_keep_waiting_runs_renews_a_run_with_a_ready_task_and_only_an_old_beat(
        store, share, monkeypatch):
    throttling(monkeypatch, {"on": True})
    start(store, job("queued", share))
    drain(worker(store))  # one object deferred
    start(store, job("due", share))  # its discovery due now, queued behind busy workers
    assert store.keep_waiting_runs(60_000) == 0  # both beaten just now
    store.clock.now += 61_000
    assert store.keep_waiting_runs(60_000) == 2  # the waiting run and the queued one
    assert store.keep_waiting_runs(60_000) == 0


def test_a_run_queued_behind_busy_workers_keeps_its_source(store, share):
    """gap T127: a run whose tasks are due but unclaimed (every worker busy elsewhere) is kept
    by live workers' loops, never taken stale while it waits its turn."""
    queued = start(store, job("queued", share))
    busy = worker(store)
    for _ in range(3):  # live workers loop, claiming nothing of it (busy with other runs)
        store.clock.now += CONFIG.stale_after_seconds * 500
        busy.store.keep_waiting_runs(int(CONFIG.heartbeat_seconds * 1000))
    assert start(store, job("queued", share)).status == "skipped_locked"
    drain(busy)
    assert latest(store, "queued").id == queued.run_id

# gap T117 S9b (the scale plan's S9b, infra R13): a rotating OAuth credential is the run's. Its
# workers share one access token, refreshed one at a time under the store's lock from the newest
# refresh token, so no worker refreshes from a token another already ended.
def running(store, name):
    """A run holding its source, as the ledger's runs are."""
    run_id, _lease = store.start_run(store.ensure_source(name, "fs"), {}, {},
                                     stale_after_ms=60_000)
    return run_id


def test_a_run_that_ended_keeps_no_shared_credential(store):
    """gap T117 S9b: a worker still refreshing after its run ended writes no credential row: the
    run's end removed the others, and this one would stay for good."""
    from pii_app.connectors.tokens import Grant
    from pii_app.jobs.credentials import SharedTokens
    from pii_app.store.store import LeaseLost

    run_id = running(store, "ended")
    with store.engine.begin() as conn:
        conn.execute(store_mod.runs.update().where(store_mod.runs.c.id == run_id)
                     .values(status="stopped"))
    with pytest.raises(LeaseLost):
        SharedTokens(store, KEY, run_id).access_token(
            "outreach-app", lambda newest: Grant("at", 7200, "rt"))
    with store.engine.connect() as conn:
        assert conn.execute(sa.select(store_mod.run_credentials)).all() == []


def test_workers_of_a_run_refresh_a_rotating_credential_one_at_a_time(store):
    import threading
    import time as clock_time

    from pii_app.connectors.tokens import Grant
    from pii_app.jobs.credentials import SharedTokens

    provider = {"refresh": "rt-1", "calls": []}  # each refresh token works once

    def refresh(newest):
        given = newest or "rt-1"  # None: the configured one
        provider["calls"].append(given)
        assert given == provider["refresh"], "refreshed from a token another worker ended"
        clock_time.sleep(0.3)  # long enough for the other worker to arrive meanwhile
        n = int(given.split("-")[1]) + 1
        provider["refresh"] = f"rt-{n}"
        return Grant(f"at-{n}", 7200, f"rt-{n}")

    run_id = running(store, "rotating")
    one, two = SharedTokens(store, KEY, run_id), SharedTokens(store, KEY, run_id)
    got = {}
    threads = [threading.Thread(target=lambda k=k, w=w: got.__setitem__(
        k, w.access_token("outreach-app", refresh))) for k, w in (("one", one), ("two", two))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert got == {"one": "at-2", "two": "at-2"} and provider["calls"] == ["rt-1"]
    # the API refused at-2: one worker refreshes from rt-2, the other then takes the new token
    assert one.access_token("outreach-app", refresh, refused="at-2") == "at-3"
    assert two.access_token("outreach-app", refresh, refused="at-2") == "at-3"
    assert provider["calls"] == ["rt-1", "rt-2"]
    store.clock.now += 7_200_000 - 59_000  # ends within a minute: refreshed first
    assert two.access_token("outreach-app", refresh) == "at-4"
    other = SharedTokens(store, KEY, running(store, "another"))  # its own token
    assert other.access_token("outreach-app", lambda newest: Grant("other", 7200, None)) == "other"
    with store.engine.connect() as conn:
        rows = conn.execute(sa.select(store_mod.run_credentials)).all()
    stored = b"".join(bytes(r.access_sealed) + bytes(r.refresh_sealed or b"") for r in rows)
    assert len(rows) == 2 and b"at-" not in stored and b"rt-" not in stored  # sealed
    assert all("outreach" not in r.identity for r in rows)
    with pytest.raises(Exception) as unreadable:  # another key cannot read it
        SharedTokens(store, LedgerKey(b"x" * 32), run_id)._unseal(
            "outreach-app", "access", rows[0].access_sealed)
    assert getattr(unreadable.value, "code", None) == "credential_unreadable"


def test_an_outreach_ledger_run_with_two_workers_refreshes_once(store, tmp_path):
    from test_outreach_connector import Org

    org = Org()
    try:
        (tmp_path / "client.secret").write_text("s3cret")
        (tmp_path / "refresh.token").write_text("rt-1")  # a job file's token, never rewritten
        outreach_job = Job.model_validate({"version": 1, "name": "crm", "source": {
            "kind": "outreach", "client_id": "app-id",
            "client_secret_secret": str(tmp_path / "client.secret"),
            "refresh_token_secret": str(tmp_path / "refresh.token"),
            "redirect_uri": "http://localhost:5173/oauth/callback",
            "api_url": f"http://127.0.0.1:{org.port}"}})
        queued = start(store, outreach_job)
        workers, turns = [worker(store, "w1"), worker(store, "w2")], []
        for _ in range(50):  # each worker takes a task in turn (drain's any() stops at the first)
            stepped = [w.step() for w in workers]
            turns.append(stepped)
            if not any(stepped):
                break
        assert all(any(t[i] for t in turns) for i in range(2))  # each worker did tasks
        run = store.latest_run(store.ensure_source("crm", "outreach"), ("completed", "partial"))
        assert run.id == queued.run_id and run.status == "completed"
        assert run.summary["failures"] == {} and run.summary["new_findings"] > 0
        assert [g["refresh_token"] for g in org.grants] == ["rt-1"]  # one refresh for both
        assert (tmp_path / "refresh.token").read_text() == "rt-1"
        with store.engine.connect() as conn:  # the shared token went with the run
            assert conn.execute(sa.select(store_mod.run_credentials)).all() == []
    finally:
        org.close()


# gap T118 (infra R7): Pause and Stop reach a ledger run's tasks at bounded checkpoints. No task
# is given out once one is asked for; the claims in hand end at their object; then a paused run
# keeps its tasks and lease for a Resume of the same run, and a stopped run cancels the rest and
# ends stopped with what it read counted, nothing unread taken to be gone.
def run_row(store, run_id):
    with store.engine.connect() as conn:
        return conn.execute(sa.select(store_mod.runs).where(store_mod.runs.c.id == run_id)).one()


def test_a_paused_ledger_run_keeps_its_tasks_and_resumes_as_the_same_run(store, share):
    queued = start(store, job("queued", share))
    w = worker(store)
    assert w.step()  # the discovery: four read tasks queued
    assert store.control_run(queued.run_id, "pause", "rev") == "pause_requested"
    drain(w)
    assert run_row(store, queued.run_id).status == "paused"
    assert store.task_counts(queued.run_id)["ready"] == 4  # none read
    assert store.claim_tasks("w2") == []
    assert store.control_run(queued.run_id, "resume", "rev") == "resumed"
    drain(w)
    run = run_row(store, queued.run_id)
    assert run.status == "completed" and run.summary["assets"] == {"scanned": 4}


def test_a_resumed_ledger_run_keeps_the_baseline_it_started_with(store, share):
    """gap T120 (infra R2): scope, settings and cutoff recorded at the start hold through a
    Pause and Resume; workers read with the job as the run recorded it."""
    from pii_app.jobs.jobs import baseline_manifest

    queued = start(store, job("queued", share))
    first = run_row(store, queued.run_id).versions["baseline"]
    w = worker(store)
    w.step()
    store.control_run(queued.run_id, "pause", "rev")
    drain(w)
    store.control_run(queued.run_id, "resume", "rev")
    drain(w)
    row = run_row(store, queued.run_id)
    assert row.status == "completed" and row.versions["baseline"] == first
    assert first["cutoff_ms"] == row.started_ms and first["consistency"] == "best_effort"
    snapshot, _versions = store.run_job_state(queued.run_id)
    recorded = baseline_manifest(Job.model_validate(snapshot), w.keyring, first["config"], 0)
    assert recorded["scope"] == first["scope"]


def test_a_claim_in_hand_ends_its_object_before_the_run_settles(store, share):
    queued = start(store, job("queued", share))
    w = worker(store)
    w.step()
    claim = store.claim_tasks("w2")[0]
    store.control_run(queued.run_id, "pause", "rev")
    assert store.finish_ledger_runs() == []  # a claim is still in hand
    w._do(claim)
    assert store.finish_ledger_runs() == [queued.run_id]
    assert run_row(store, queued.run_id).status == "paused"
    counts = store.task_counts(queued.run_id)
    assert (counts["done"], counts["ready"]) == (2, 3)  # the discovery and the claimed object


def test_a_stopped_ledger_run_cancels_what_is_left_and_frees_its_source(store, share):
    queued = start(store, job("queued", share))
    w = worker(store)
    w.step()
    w.step()  # one object read
    assert store.control_run(queued.run_id, "stop", "rev") == "stop_requested"
    drain(w)
    run = run_row(store, queued.run_id)
    assert run.status == "stopped"
    assert run.summary["assets"] == {"scanned": 1, "cancelled": 3}
    assert run.summary["failures"] == {}
    assert store.task_counts(queued.run_id)["cancelled"] == 3
    objects, _ = found(store, "queued")
    assert len(objects) == 1  # what it read stays; nothing unread is recorded or made gone
    assert start(store, job("queued", share)).status == "queued"  # the source is free


def test_stop_ends_a_ledger_run_with_no_worker_left_at_once(store, share):
    queued = start(store, job("queued", share))
    worker(store).step()
    store.clock.now += store_mod.STALE_RUN_MS + 1
    assert store.control_run(queued.run_id, "stop", "rev") == "stopped"
    assert store.task_counts(queued.run_id)["cancelled"] == 4
    assert start(store, job("queued", share)).status == "queued"


def test_a_paused_ledger_run_whose_source_was_taken_cannot_resume(store, share):
    queued = start(store, job("queued", share))
    w = worker(store)
    w.step()
    store.control_run(queued.run_id, "pause", "rev")
    drain(w)
    store.clock.now += 10 * 60_000  # the paused run's lease went stale
    later = start(store, job("queued", share))
    assert later.status == "queued"
    # gap T114: it can never resume, so it ends abandoned, its tasks cancelled and unsealed
    assert run_row(store, queued.run_id).status == "abandoned"
    left = [t for t in task_rows(store, queued.run_id, "read") if t.status != "done"]
    assert left and {(t.status, t.error_code, t.ref_sealed) for t in left} == {
        ("cancelled", "run_abandoned", None)}
    with pytest.raises(ValueError, match="run_not_controllable"):
        store.control_run(queued.run_id, "resume", "rev")
    assert [c.run_id for c in store.claim_tasks("w3")] == [later.run_id]  # its lease untouched


# gap T122: alerts in ledger runs. Each object's commit keeps its new findings by data type and tier
# and any schema drift; the run's last transaction enqueues what run_job would send, and the worker
# that ended it delivers them, at least once.
@pytest.fixture
def hooks(tmp_path):
    from test_jobs import Webhook

    made = []

    def make(name):
        hook = Webhook()
        made.append(hook)
        secret = tmp_path / f"{name}.url"
        secret.write_text(hook.url)
        return hook, [{"kind": "webhook", "url_secret": str(secret)}]

    yield make
    for hook in made:
        hook.close()


def _comparable(event):
    """What two runs over the same files must agree on (ids and names differ)."""
    return {key: value for key, value in event["payload"].items()
            if key not in ("run_id", "asset_ids")}


def kinds_of(hook):
    return [e["kind"] for e in hook.events]


def test_a_ledger_runs_alerts_are_those_a_run_sends(store, share, hooks):
    plain, plain_alerts = hooks("plain")
    queued, queued_alerts = hooks("queued")
    run_job(job("direct", share, alerts=plain_alerts), store=store, pipeline=Pipeline(),
            keyring=KEYRING, settings=SETTINGS, config=CONFIG)
    started = start(store, job("queued", share, alerts=queued_alerts))
    drain(worker(store, "w1"), worker(store, "w2"))
    assert kinds_of(queued) == kinds_of(plain) == ["new_findings"]
    sent, expected = queued.events[0]["payload"], plain.events[0]["payload"]
    assert _comparable(queued.events[0]) == _comparable(plain.events[0])
    assert sent["run_id"] == started.run_id and len(sent["asset_ids"]) == len(expected["asset_ids"])
    assert "locators" not in sent  # include_paths not asked: no masked paths either
    assert store.pending_event_count(store.source_id("queued")) == 0


def test_a_partial_ledger_run_says_what_failed(store, share, hooks, monkeypatch):
    from pii_app.connectors.base import AssetReadError
    from pii_app.connectors.fs import FsConnector

    real = FsConnector.read

    def read(self, ref):
        if ref.filename == "people.csv":
            raise AssetReadError("asset_unreadable")
        return real(self, ref)

    monkeypatch.setattr(FsConnector, "read", read)
    hook, alerts = hooks("partial")
    start(store, job("queued", share, alerts=alerts))
    drain(worker(store))
    sent = {e["kind"]: e["payload"] for e in hook.events}
    assert set(sent) == {"new_findings", "run_partial"}
    assert sent["run_partial"]["failures"] == {"asset_unreadable": 1}


def test_a_ledger_run_whose_listing_fails_sends_run_failed(store, tmp_path, hooks):
    hook, alerts = hooks("failed")
    queued = start(store, job("gone", tmp_path / "missing", alerts=alerts))
    drain(worker(store))
    assert kinds_of(hook) == ["run_failed"]
    sent = hook.events[0]["payload"]
    assert sent["run_id"] == queued.run_id and sent["error"] == "source_root_missing"


def test_a_ledger_run_whose_source_cannot_be_set_up_sends_run_failed(store, share, hooks,
                                                                     monkeypatch):
    """gap T122: a discovery that fails before listing (its connector cannot be built) ends the
    run failed, and the worker that ended it sends run_failed at once, as for a failed listing."""
    from pii_app.connectors.base import SourceError

    def broken(job_, keyring):
        raise SourceError("source_secret_missing")

    hook, alerts = hooks("setup")
    queued = start(store, job("queued", share, alerts=alerts))
    monkeypatch.setattr(ledger, "build_connector", broken)
    drain(worker(store))
    assert kinds_of(hook) == ["run_failed"]
    assert hook.events[0]["payload"]["run_id"] == queued.run_id
    assert store.pending_event_count(store.source_id("queued")) == 0


def test_a_ledger_runs_events_are_enqueued_once_and_kept_when_delivery_fails(store, share, hooks):
    hook, alerts = hooks("down")
    hook.status = 503  # the destination is down: the events stay in the outbox
    queued = start(store, job("queued", share, alerts=alerts))
    w = worker(store)
    drain(w)
    for _ in range(3):
        w.step()  # settled once: nothing enqueued again
    with store.engine.connect() as conn:
        events = store_mod.alert_events
        kinds = [r.kind for r in conn.execute(sa.select(events)
                                              .where(events.c.run_id == queued.run_id))]
    assert kinds == ["new_findings"] and hook.events == []
    assert store.pending_event_count(store.source_id("queued")) == 1
    hook.status = 200
    store.clock.now += 60_000
    start(store, job("queued", share, alerts=alerts))  # the next run sends what was left first
    assert kinds_of(hook) == ["new_findings"]


def test_compose_events_reads_drift_and_new_tables_from_outcomes():
    from types import SimpleNamespace

    def task(outcome, status="done", kind="read", locator="db.[NAME#x1]"):
        return SimpleNamespace(kind=kind, status=status, outcome=outcome, locator=locator)

    alerts = [{"kind": "webhook", "url_secret": "/run/hook", "include_paths": True}]
    snapshot = job("db", "/data", alerts=alerts).model_dump(mode="json")
    drift = {"columns_added": ["[COL#a1]"], "columns_dropped": [], "new_entities": {}}
    found = [task({"result": "scanned", "asset_id": "a1", "new_by": {"EMAIL|CONFIDENTIAL": 2},
                   "drift": drift, "first_seen": False}),
             task({"result": "scanned", "asset_id": "a2", "new_by": {}, "first_seen": True}),
             task({"result": "failed", "failure": "asset_unreadable"}, status="done"),
             task(None, status="failed")]
    events = dict(ledger.compose_events(snapshot, {"ledger": {"first_run": False}}, "r1",
                                        "partial", {"failures": {"asset_unreadable": 1}}, found))
    assert events["new_findings"] == {"run_id": "r1", "new_findings": 2,
                                      "by_entity": {"EMAIL": 2}, "by_tier": {"CONFIDENTIAL": 2},
                                      "asset_ids": ["a1"], "locators": ["db.[NAME#x1]"]}
    assert events["schema_drift"] == {"run_id": "r1", "tables": [{"asset_id": "a1", **drift}],
                                      "new_table_asset_ids": ["a2"]}
    assert events["run_partial"]["failures"] == {"asset_unreadable": 1}
    first = dict(ledger.compose_events(snapshot, {"ledger": {"first_run": True}}, "r1",
                                       "completed", {}, found))
    assert first["schema_drift"]["new_table_asset_ids"] == []  # a first run's tables are not new
    no_alerts = job("db", "/data").model_dump(mode="json")
    assert ledger.compose_events(no_alerts, {}, "r1", "completed", {}, found) == []


# gap T123: retention rules in ledger runs. Every worker judges the run's objects against the date
# the run started (recorded with its versions), and the summary counts those past their limit.
MAIL_RULE = "version: 1\nrules:\n  - name: mail-1y\n    keep_days: 365\n    clock: mtime\n" \
            "    entities: [EMAIL]\n"


def retention_of(store, name):
    source_id = store.ensure_source(name, "fs")
    return {a.locator: {r["rule"]: r["status"] for r in a.asset_metadata.get("retention", [])}
            for a in store.assets_for_source(source_id)}


def test_a_ledger_run_judges_retention_as_a_run_does(store, share, tmp_path):
    import time as clock

    rules = tmp_path / "rules.yaml"
    rules.write_text(MAIL_RULE)
    old = clock.time() - 400 * 86_400
    os.utime(share / "notes.txt", (old, old))  # holds an email, older than a year
    store.clock.now = int(clock.time() * 1000)
    direct = run_job(job("direct", share, retention_rules_ref=str(rules)), store=store,
                     pipeline=Pipeline(), keyring=KEYRING, settings=SETTINGS, config=CONFIG)
    queued = start(store, job("queued", share, retention_rules_ref=str(rules)))
    drain(worker(store, "w1"), worker(store, "w2"))
    run = run_row(store, queued.run_id)
    assert direct.summary["retention"] == {"assets_exceeding": 1}
    assert run.summary["retention"] == direct.summary["retention"]
    assert retention_of(store, "queued") == retention_of(store, "direct")
    assert retention_of(store, "queued")["notes.txt"] == {"mail-1y": "exceeds"}


def test_every_worker_uses_the_date_the_run_started(store, share, tmp_path):
    import time as clock

    rules = tmp_path / "rules.yaml"
    rules.write_text(MAIL_RULE)
    near = clock.time() - 360 * 86_400  # five days inside the limit when the run starts
    os.utime(share / "notes.txt", (near, near))
    store.clock.now = int(clock.time() * 1000)
    start(store, job("queued", share, retention_rules_ref=str(rules)))
    store.clock.now += 30 * 86_400_000  # the workers read a month later
    drain(worker(store))
    assert retention_of(store, "queued")["notes.txt"] == {"mail-1y": "within"}


def test_unreadable_rules_stop_a_ledger_run_before_it_starts(store, share, tmp_path):
    with pytest.raises(JobConfigError) as error:
        start(store, job("queued", share, retention_rules_ref=str(tmp_path / "missing.yaml")))
    assert error.value.code.startswith("retention_rules")
    assert store.source_id("queued") is None or store.runs_for_source(
        store.source_id("queued"), 5) == []


# gap T128 (infra R29): bulk discovery stays read only, superseding gap T124's copy after each ledger
# run. A job whose transform runs after each run is refused before a ledger run starts; one whose
# copy is written on request runs, writing none.
@pytest.fixture
def sql_source(tmp_path):
    from test_transform import _make_source

    source = f"sqlite:///{tmp_path / 'source.db'}"
    _make_source(source)
    (tmp_path / "source.url").write_text(source)
    (tmp_path / "target.url").write_text(f"sqlite:///{tmp_path / 'copy.db'}")
    return {"tmp": tmp_path, "source": source, "target": f"sqlite:///{tmp_path / 'copy.db'}",
            "schema": None, "home": "main"}


def test_a_ledger_run_refuses_a_copy_after_each_run(store, sql_source):
    from test_transform import _job

    with pytest.raises(JobConfigError) as refused:
        start(store, _job(sql_source, after_each_run=True))
    assert (refused.value.code, refused.value.fields) == (
        "ledger_unsupported", ["transform.after_each_run"])
    assert store.source_id(_job(sql_source).name) is None  # nothing started, nothing queued
    assert not (sql_source["tmp"] / "copy.db").exists()


def test_a_ledger_run_of_a_job_copied_on_request_writes_no_copy(store, sql_source):
    from test_transform import _job

    queued = start(store, _job(sql_source))
    drain(worker(store))
    run = run_row(store, queued.run_id)
    assert run.status == "completed" and "transform" not in run.summary
    assert not (sql_source["tmp"] / "copy.db").exists()
    with store.engine.connect() as conn:
        kinds = {r.kind for r in conn.execute(sa.select(store_mod.tasks.c.kind)
                                              .where(store_mod.tasks.c.run_id == queued.run_id))}
    assert kinds == {"discover", "read"}


# gap T125: copybooks in ledger runs. The run's settings hash holds its copybooks' layouts, as
# run_job's does, so a changed copybook re-reads the files; a worker whose own copybooks differ
# from those the run started with reads nothing.
@pytest.fixture
def mainframe(tmp_path):
    from test_mainframe import COPYBOOK, record

    root = tmp_path / "mf"
    root.mkdir()
    (root / "CUSTMAST.dat").write_bytes(record(1, "asha@example.com", -12345)
                                         + record(2, "ravi@example.com", 500))
    copybook = tmp_path / "CUSTREC.cpy"
    copybook.write_text(COPYBOOK)
    return root, copybook


def mf_job(name, mainframe):
    root, copybook = mainframe
    return Job.model_validate({"version": 1, "name": name, "full_rescan_every": 1000, "source": {
        "kind": "fs", "root": str(root),
        "copybooks": [{"include": "CUST*.dat", "copybook": str(copybook)}]}})


def test_a_ledger_run_decodes_records_as_a_run_does(store, mainframe):
    direct = run_job(mf_job("direct", mainframe), store=store, pipeline=Pipeline(),
                     keyring=KEYRING, settings=SETTINGS, config=CONFIG)
    queued = start(store, mf_job("queued", mainframe))
    drain(worker(store, "w1"), worker(store, "w2"))
    run = run_row(store, queued.run_id)
    assert run.status == "completed" and run.summary["assets"] == direct.summary["assets"]
    assert found(store, "queued") == found(store, "direct") and found(store, "queued")[1]
    assert run.versions["scan_config_hash"] == latest(store, "direct").versions["scan_config_hash"]


def test_a_changed_copybook_rereads_in_a_ledger_run(store, mainframe):
    from test_mainframe import COPYBOOK

    start(store, mf_job("queued", mainframe))
    drain(worker(store))
    store.clock.now += 60_000
    start(store, mf_job("queued", mainframe))
    drain(worker(store))
    assert latest(store, "queued").summary["assets"] == {"skipped_unchanged": 1}
    mainframe[1].write_text(COPYBOOK + "      * reviewed\n")
    store.clock.now += 60_000
    start(store, mf_job("queued", mainframe))
    drain(worker(store))
    assert latest(store, "queued").summary["assets"] == {"scanned": 1}


def test_a_worker_with_another_copybook_reads_nothing(store, mainframe):
    from test_mainframe import COPYBOOK

    queued = start(store, mf_job("queued", mainframe))
    mainframe[1].write_text(COPYBOOK + "      * edited on this machine\n")
    drain(worker(store))
    assert store.task_counts(queued.run_id)["done"] == 0
    with store.engine.connect() as conn:
        code = conn.execute(sa.select(store_mod.tasks.c.error_code)
                            .where(store_mod.tasks.c.run_id == queued.run_id)).scalar()
    assert code == "ledger_config_mismatch"  # handed back for a worker with the run's layouts


def test_a_bad_copybook_stops_a_ledger_run_before_it_starts(store, mainframe):
    mainframe[1].write_text("000100 01  BROKEN.\n000200     05  X PIC Q(3).\n")
    with pytest.raises(JobConfigError):
        start(store, mf_job("queued", mainframe))


# gap T126: change feeds in ledger runs. The discovery takes the change checkpoint before it lists
# and keeps it with its task; the run keeps it as the source's when it ends completed or partial,
# and the changes runs between full runs stay plain runs.
@pytest.fixture
def graph(tmp_path, monkeypatch):
    from test_sharepoint_connector import Graph

    monkeypatch.setattr("pii_app.connectors.sharepoint.time.sleep", lambda s: None)
    g = Graph()
    secret = tmp_path / "client.secret"
    secret.write_text("s3cret")
    g.secret = str(secret)
    yield g
    g.close()


def feed_job(name, graph):
    from test_sharepoint_connector import delta_job, source

    return delta_job(**source(graph)).model_copy(update={"name": name})


def checkpoint_of(store, name):
    return store.change_checkpoint(store.ensure_source(name, "sharepoint"))


def test_a_ledger_run_keeps_the_change_checkpoint_a_run_keeps(store, graph, monkeypatch):
    from test_sharepoint_connector import FILES, file_item

    run_job(feed_job("direct", graph), store=store, pipeline=Pipeline(), keyring=KEYRING,
            settings=SETTINGS, config=CONFIG)
    queued = start(store, feed_job("queued", graph))
    assert queued.run_id and checkpoint_of(store, "queued") is None  # none until the run ends
    drain(worker(store, "w1"), worker(store, "w2"))
    run = run_row(store, queued.run_id)
    assert run.status == "partial"  # secret.txt is refused (403), as in a plain run
    assert run.versions["baseline"]["consistency"] == "baseline_plus_changes"
    state = checkpoint_of(store, "queued")
    assert state == checkpoint_of(store, "direct")
    assert state["delta"].endswith("token=t0") and list(state["folders"]) == ["dirA"]
    assert "Payroll" not in json.dumps(state)  # folder names only as keyed digests
    # the changes run after it is a plain run, reading from the ledger run's checkpoint
    monkeypatch.setitem(FILES, "f2", ("notes.txt", b"write to new@example.com"))
    graph.delta = {"t0": {"value": [file_item("f2", "notes.txt", "root1", "e2b"),
                                    {"id": "f1", "deleted": {}}], "next": "t1"}}
    store.clock.now += 60_000
    changes = run_job(feed_job("queued", graph), store=store, pipeline=Pipeline(),
                      keyring=KEYRING, settings=SETTINGS, config=CONFIG, delta=True)
    assert changes.status == "changes" and changes.summary["changes"] == {"read": 1, "removed": 1}
    assert checkpoint_of(store, "queued")["delta"].endswith("token=t1")


def test_a_stopped_ledger_run_keeps_no_change_checkpoint(store, graph):
    queued = start(store, feed_job("queued", graph))
    w = worker(store)
    w.step()  # the discovery: checkpoint taken, kept with its task
    assert store.control_run(queued.run_id, "stop", "rev") == "stop_requested"
    drain(w)
    assert run_row(store, queued.run_id).status == "stopped"
    assert checkpoint_of(store, "queued") is None


def test_a_failed_ledger_listing_keeps_no_change_checkpoint(store, graph):
    from test_sharepoint_connector import delta_job, source

    queued = start(store, delta_job(**source(graph, drive="Nope")))
    drain(worker(store))
    run = run_row(store, queued.run_id)
    assert (run.status, run.error_code) == ("failed", "sharepoint_drive_missing")
    assert checkpoint_of(store, "hr-site") is None


def test_run_ledger_and_changes_together_are_refused(capsys, monkeypatch):
    from pii_app import cli

    monkeypatch.setattr("sys.argv", ["privacy-scan", "run", "--job", "job.yaml", "--ledger",
                                     "--changes"])
    with pytest.raises(SystemExit) as stop:
        cli.main()
    assert stop.value.code == 2 and "not allowed with" in capsys.readouterr().err


# gap T129: `serve --ledger`. Each due full run is queued in the ledger for the workers; the watch's
# changes runs stay in serve and wait while the ledger run holds the source, their paths kept.
class Watcher:
    def __init__(self):
        self.ready, self.discarded = set(), 0

    def take(self):
        ready, self.ready = self.ready, set()
        return ready

    def discard(self):
        self.discarded += 1
        self.ready = set()


def serve_ledger(store, job_, watcher, outcomes):
    from functools import partial

    from pii_app.jobs.scheduler import Scheduler

    def full(job_, started_by=None):
        return ledger.start_ledger_run(job_, store=store, pipeline=Pipeline(), keyring=KEYRING,
                                       settings=SETTINGS, config=CONFIG, ledger_key=KEY,
                                       started_by=started_by)

    plain = partial(run_job, store=store, pipeline=Pipeline(), keyring=KEYRING,
                    settings=SETTINGS, config=CONFIG)
    return Scheduler([job_], store, full, on_outcome=lambda j, out: outcomes.append(out.status),
                     watchers={job_.name: watcher},
                     run_changes=lambda j, paths: plain(j, only=paths),
                     stale_after_ms=int(CONFIG.stale_after_seconds * 1000))


def test_serve_ledger_queues_the_full_run_and_reads_changes_after_it(store, share):
    watcher, outcomes = Watcher(), []
    watched = job("queued", share, interval_minutes=15, watch=True)
    scheduler = serve_ledger(store, watched, watcher, outcomes)
    assert scheduler.run_pending() == 1 and outcomes == ["queued"] and watcher.discarded == 1
    assert scheduler.run_pending() == 0  # the queued run counts as the job's run
    (share / "notes.txt").write_text("Now also lena.ortiz@example.net\n")
    watcher.ready = {"notes.txt"}
    assert scheduler.run_changed() == 0 and watcher.ready == {"notes.txt"}  # the run holds it
    drain(worker(store))
    assert latest(store, "queued").status == "completed"
    assert scheduler.run_changed() == 1 and outcomes == ["queued", "changes"]
    source_id = store.ensure_source("queued", "fs")
    assert [r.status for r in store.runs_for_source(source_id, 5)] == ["changes", "completed"]


def test_serve_ledger_queues_a_scan_now_as_the_askers_run(store, share):
    watcher, outcomes = Watcher(), []
    scheduler = serve_ledger(store, job("queued", share, interval_minutes=15), watcher, outcomes)
    scheduler.run_pending()
    drain(worker(store))
    store.clock.now += 60_000
    assert store.request_job_scan("queued", "admin@example.com")
    assert scheduler.run_pending() == 1 and outcomes == ["queued", "queued"]
    asked = store.latest_run(scheduler.source_ids["queued"])
    assert asked.status == "running" and asked.started_by == "admin@example.com"
    assert store.control_run(asked.id, "stop", "admin@example.com") in ("stop_requested", "stopped")


def cli_env(tmp_path):
    import secrets

    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    key = tmp_path / "ledger.key"
    key.write_text(secrets.token_hex(32))
    key.chmod(0o600)
    return {**os.environ, "PII_STORE_URL": URL, "PII_HMAC_KEYRING": str(ring),
            "PII_LEDGER_KEY_FILE": str(key), "PII_NER_PROVIDER": "none", "PII_OCR": "off"}


def job_file(tmp_path, name, root, extra=""):
    path = tmp_path / f"{name}.yaml"
    path.write_text(f"version: 1\nname: {name}\ninterval_minutes: 60\n"
                    f"source: {{kind: fs, root: '{root}'}}\n{extra}")
    return path


def test_cli_serve_ledger_queues_the_run_then_exits_cleanly(store, share, tmp_path):
    import signal
    import subprocess
    import sys

    proc = subprocess.Popen(
        [sys.executable, "-m", "pii_app.cli", "serve", "--job",
         str(job_file(tmp_path, "queued", share)), "--ledger"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=cli_env(tmp_path))
    try:
        line = json.loads(proc.stdout.readline())
        assert (line["job"], line["status"]) == ("queued", "queued")
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=30) == 0
    finally:
        proc.kill()
    with store.engine.connect() as conn:
        kinds = [r.kind for r in conn.execute(sa.select(store_mod.tasks.c.kind))]
    assert kinds == ["discover"]  # queued for the workers, nothing read by serve


# gap T130 (infra R29): distributed mode chosen per job. A job with `ledger: true` is queued by a
# plain `run` and by `serve`; the other jobs of the same serve still run in it, as before.
def test_cli_run_of_a_ledger_job_queues_it(store, share, tmp_path):
    import subprocess
    import sys

    done = subprocess.run(
        [sys.executable, "-m", "pii_app.cli", "run", "--job",
         str(job_file(tmp_path, "queued", share, "ledger: true\n"))],
        capture_output=True, text=True, env=cli_env(tmp_path), timeout=120)
    assert done.returncode == 0 and json.loads(done.stdout)["status"] == "queued"
    drain(worker(store))
    assert latest(store, "queued").status == "completed"


def test_cli_serve_queues_only_the_ledger_jobs(store, share, tmp_path):
    import signal
    import subprocess
    import sys

    other = tmp_path / "other"
    other.mkdir()
    (other / "a.txt").write_text("call +1 415 555 0199\n")
    proc = subprocess.Popen(
        [sys.executable, "-m", "pii_app.cli", "serve",
         "--job", str(job_file(tmp_path, "queued", share, "ledger: true\n")),
         "--job", str(job_file(tmp_path, "plain", other))],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=cli_env(tmp_path))
    try:
        lines = [json.loads(proc.stdout.readline()) for _ in range(2)]
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=30) == 0
    finally:
        proc.kill()
    assert {(line["job"], line["status"]) for line in lines} == {
        ("queued", "queued"), ("plain", "completed")}
    with store.engine.connect() as conn:
        kinds = [r.kind for r in conn.execute(sa.select(store_mod.tasks.c.kind))]
    assert kinds == ["discover"]  # only the ledger job's run is in the ledger


# gap T131: a ledger run's figures are kept as it ends (or pauses), not object by object
def summary_row(store, name):
    with store.engine.connect() as conn:
        return conn.execute(sa.select(store_mod.source_summaries).where(
            store_mod.source_summaries.c.source_id == store.ensure_source(name, "fs"))).first()


def test_a_ledger_runs_figures_are_kept_when_it_ends(store, share):
    queued = start(store, job("queued", share))
    w = worker(store)
    w.step()  # the discovery
    w.step()  # one object read
    assert summary_row(store, "queued") is None  # nothing kept while it reads
    drain(w)
    row = summary_row(store, "queued")
    assert latest(store, "queued").id == queued.run_id
    assert row.assets_scanned == 4 and sum(f["count"] for f in row.findings) > 0


def test_a_paused_ledger_run_keeps_the_figures_of_what_it_read(store, share):
    queued = start(store, job("queued", share))
    w = worker(store)
    w.step()
    w.step()
    store.control_run(queued.run_id, "pause", "rev")
    drain(w)
    assert summary_row(store, "queued").assets_scanned == 1
