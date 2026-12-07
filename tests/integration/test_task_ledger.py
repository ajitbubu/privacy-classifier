"""The task ledger on PostgreSQL (gap T114; the scale plan's S4a, infra F2 and F3): tasks claimed
with FOR UPDATE SKIP LOCKED, each claim a new generation; a commit is fenced on the claim and on
the run's source lease, so a worker that crashed and came back, or a task delivered twice, writes
nothing. Runs only when PII_TEST_POSTGRES_URL points at a disposable test database (its tables are
dropped). Invented names only."""

import os
import threading
import uuid

import pytest
import sqlalchemy as sa

from pii_app.audit.keys import LedgerKey
from pii_app.connectors.base import AssetRef
from pii_app.jobs.tasks import object_key, seal_ref, unseal_ref
from pii_app.store import store as store_mod
from pii_app.store.store import AssetRecord, LeaseLost, Store

URL = os.getenv("PII_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not URL, reason="PII_TEST_POSTGRES_URL not set")
KEY = LedgerKey(b"l" * 32)
STALE = 120_000


class Clock:
    def __init__(self, now=1_000_000):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def ledger():
    engine = sa.create_engine(URL)
    with engine.begin() as conn:  # every table there is, so later migrations' are dropped too
        existing = sa.MetaData()
        existing.reflect(bind=conn)
        existing.drop_all(bind=conn)
    engine.dispose()
    store_mod.migrate(URL)
    clock = Clock()
    store = Store(URL, clock=clock)
    source_id = store.ensure_source("share", "fs")
    run_id, lease = store.start_run(source_id, {}, {}, stale_after_ms=STALE)
    yield {"store": store, "clock": clock, "lease": lease, "run_id": run_id,
           "source_id": source_id}
    store.close()


def ref(i):
    return AssetRef(f"HR/person-{i}/file{i}.txt", f"file{i}.txt", f"d{i}", {"size_bytes": i})


def add(env, count, start=0):
    items = []
    for i in range(start, start + count):
        task_id = str(uuid.uuid4())
        items.append({"id": task_id, "kind": "read", "locator": f"HR/[NAME#x{i}]/file{i}.txt",
                      "object_key": object_key(KEY, env["run_id"], ref(i).locator),
                      "ref_sealed": seal_ref(KEY, env["run_id"], task_id, ref(i))})
    return env["store"].add_tasks(env["lease"], items)


def record(locator):
    return AssetRecord(locator, "d", "h", "full", "UNDETERMINED", {})


def assets(env):
    return [a.locator for a in env["store"].assets_for_source(env["source_id"])]


def test_a_repeated_listing_adds_no_second_task(ledger):
    assert add(ledger, 3) == 3
    assert add(ledger, 3) == 0  # the same objects again
    assert add(ledger, 4) == 1  # one new
    assert ledger["store"].task_counts(ledger["run_id"])["ready"] == 4


def test_a_claimed_reference_unseals_and_the_ledger_holds_no_raw_path(ledger):
    add(ledger, 1)
    [claim] = ledger["store"].claim_tasks("w1")
    assert unseal_ref(KEY, claim.run_id, claim.task_id, claim.ref_sealed) == ref(0)
    with ledger["store"].engine.connect() as conn:
        dumped = " ".join(str(v) for row in conn.execute(sa.select(store_mod.tasks)).all()
                          for v in row)
    assert "person-0" not in dumped


def test_workers_claiming_at_once_never_get_the_same_task(ledger):
    add(ledger, 60)
    got: dict[str, list[str]] = {}

    def work(name):
        store = Store(URL, clock=ledger["clock"])
        mine = got.setdefault(name, [])
        while claims := store.claim_tasks(name, limit=4):
            mine.extend(c.task_id for c in claims)
        store.close()

    threads = [threading.Thread(target=work, args=(f"w{i}",)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    every = [task for tasks in got.values() for task in tasks]
    assert len(every) == 60 and len(set(every)) == 60


def test_a_worker_that_stalled_and_came_back_writes_nothing(ledger):  # infra F2
    store, clock = ledger["store"], ledger["clock"]
    add(ledger, 1)
    [stalled] = store.claim_tasks("w1")
    clock.now += 60_000
    store.heartbeat(ledger["lease"])  # the run is alive; only the worker stopped
    clock.now += 61_000
    assert store.sweep_tasks(stale_after_ms=60_000) == {"ready": 1, "dead": 0}
    [taken] = store.claim_tasks("w2")
    assert (taken.task_id, taken.generation) == (stalled.task_id, stalled.generation + 1)
    with pytest.raises(LeaseLost):
        store.commit_task(stalled, record("HR/a.txt"), [])
    assert assets(ledger) == []
    store.commit_task(taken, record("HR/a.txt"), [])
    assert assets(ledger) == ["HR/a.txt"]
    assert store.task_counts(ledger["run_id"])["done"] == 1


def test_a_task_delivered_twice_is_written_once(ledger):  # infra F3
    store = ledger["store"]
    add(ledger, 1)
    [claim] = store.claim_tasks("w1")
    store.commit_task(claim, record("HR/a.txt"), [])
    with pytest.raises(LeaseLost):
        store.commit_task(claim, record("HR/a.txt"), [])
    assert store.claim_tasks("w2") == []  # done: never offered again
    assert assets(ledger) == ["HR/a.txt"]


def test_a_task_whose_workers_keep_dying_is_dead_not_empty(ledger):
    store, clock = ledger["store"], ledger["clock"]
    add(ledger, 1)
    for attempt in range(3):
        [claim] = store.claim_tasks(f"w{attempt}")
        clock.now += 61_000
        store.heartbeat(ledger["lease"])
        swept = store.sweep_tasks(stale_after_ms=60_000, max_attempts=3)
        assert swept == ({"ready": 0, "dead": 1} if attempt == 2 else {"ready": 1, "dead": 0})
    assert store.task_counts(ledger["run_id"])["dead"] == 1
    with store.engine.connect() as conn:
        code = conn.execute(sa.select(store_mod.tasks.c.error_code)).scalar()
    assert code == "task_attempts_exhausted"


def test_a_beating_worker_keeps_its_claim(ledger):
    store, clock = ledger["store"], ledger["clock"]
    add(ledger, 1)
    [claim] = store.claim_tasks("w1")
    for _ in range(3):
        clock.now += 50_000
        store.heartbeat_task(claim)  # also renews the run's lease
        assert store.sweep_tasks(stale_after_ms=60_000) == {"ready": 0, "dead": 0}
    store.commit_task(claim, record("HR/a.txt"), [])


def test_a_throttled_task_waits_and_a_failed_one_keeps_its_code(ledger):
    store, clock = ledger["store"], ledger["clock"]
    add(ledger, 2)
    first, second = store.claim_tasks("w1", limit=2)
    store.fail_task(first, "source_throttled", retry_after_ms=30_000)
    store.fail_task(second, "file_parse_failed")
    assert store.claim_tasks("w1") == []
    clock.now += 30_000
    [again] = store.claim_tasks("w1")
    assert again.task_id == first.task_id
    counts = store.task_counts(ledger["run_id"])
    assert (counts["claimed"], counts["failed"]) == (1, 1)


def test_once_another_run_takes_the_source_the_old_runs_tasks_stop(ledger):
    store, clock = ledger["store"], ledger["clock"]
    add(ledger, 2)
    [claim] = store.claim_tasks("w1")
    clock.now += STALE + 1  # nobody renewed the run's lease
    _new_run, new_lease = store.start_run(ledger["source_id"], {}, {}, stale_after_ms=STALE)
    assert new_lease is not None
    with pytest.raises(LeaseLost):
        store.commit_task(claim, record("HR/a.txt"), [])
    assert store.claim_tasks("w2") == []  # the abandoned run's other task is not offered
    assert assets(ledger) == []


def test_a_run_of_many_tasks_is_summed_a_block_at_a_time(ledger):
    """gap T114: a run's tasks are read a block at a time (1,000) when it ends, its summary and
    alerts counted as before, every task once, never all held."""
    store = ledger["store"]
    add(ledger, 2_500)
    with store.engine.begin() as conn:
        conn.execute(store_mod.tasks.update().where(store_mod.tasks.c.run_id == ledger["run_id"])
                     .values(status="done", outcome={"result": "scanned", "new": 1}))
        conn.execute(store_mod.tasks.insert().values(
            id=str(uuid.uuid4()), run_id=ledger["run_id"], kind="discover", status="done",
            object_key="d" * 64,
            attempts=1, not_before_ms=0, created_ms=0, generation=1))
    seen = []

    def compose(snapshot, versions, run_id, status, summary, found):
        seen.append(sum(1 for _ in found))  # gone through again, after the summary
        return []

    assert store.finish_ledger_runs(compose) == [ledger["run_id"]]
    with store.engine.connect() as conn:
        summary = conn.execute(sa.select(store_mod.runs.c.summary)
                               .where(store_mod.runs.c.id == ledger["run_id"])).scalar_one()
    assert summary["assets"] == {"scanned": 2_500} and summary["new_findings"] == 2_500
    assert summary["ledger"] == {"tasks": 2_501} and seen == [2_501]


def sealed(env):
    """Each task's status and whether it still holds its sealed reference."""
    with env["store"].engine.connect() as conn:
        rows = conn.execute(sa.select(store_mod.tasks.c.status, store_mod.tasks.c.ref_sealed)
                            .where(store_mod.tasks.c.run_id == env["run_id"])).all()
    return sorted((r.status, r.ref_sealed is not None) for r in rows)


def test_a_task_that_ended_keeps_no_sealed_reference(ledger):
    """gap T114: the raw object reference is kept while a task may still be read, never after:
    done, failed and dead tasks drop it."""
    store, clock = ledger["store"], ledger["clock"]
    add(ledger, 4)
    done, failed, dying, waiting = store.claim_tasks("w1", limit=4)
    store.commit_task(done, record("HR/a.txt"), [])
    store.fail_task(failed, "file_parse_failed")
    store.fail_task(waiting, "source_throttled", retry_after_ms=1_000)  # still to be read
    clock.now += 61_000  # dying's worker stopped beating, its one attempt spent
    store.heartbeat(ledger["lease"])
    assert store.sweep_tasks(stale_after_ms=60_000, max_attempts=1) == {"ready": 0, "dead": 1}
    assert sealed(ledger) == [("dead", False), ("done", False), ("failed", False),
                              ("ready", True)]


def test_a_run_that_goes_stale_has_its_tasks_cancelled_when_the_source_is_taken(ledger):
    """gap T114: an abandoned run's tasks are never read: cancelled, unsealed, its shared
    credential removed."""
    store, clock = ledger["store"], ledger["clock"]
    add(ledger, 2)
    with store.engine.begin() as conn:
        conn.execute(store_mod.run_credentials.insert().values(
            identity="i" * 64, run_id=ledger["run_id"], version=0, access_expires_ms=0,
            updated_ms=0))
    clock.now += STALE + 1
    _new_run, new_lease = store.start_run(ledger["source_id"], {}, {}, stale_after_ms=STALE)
    assert new_lease is not None
    assert sealed(ledger) == [("cancelled", False), ("cancelled", False)]
    with store.engine.connect() as conn:
        assert conn.execute(sa.select(store_mod.run_credentials)).all() == []


def test_a_stopped_run_with_no_task_left_loses_its_shared_credential(ledger):
    """gap T117 S9b: a Stop on a paused run removes its credential even with no task left."""
    store = ledger["store"]
    with store.engine.begin() as conn:
        conn.execute(store_mod.runs.update().where(store_mod.runs.c.id == ledger["run_id"])
                     .values(status="paused"))
        conn.execute(store_mod.run_credentials.insert().values(
            identity="i" * 64, run_id=ledger["run_id"], version=0, access_expires_ms=0,
            updated_ms=0))
    assert store.control_run(ledger["run_id"], "stop", "rev") == "stopped"
    with store.engine.connect() as conn:
        assert conn.execute(sa.select(store_mod.run_credentials)).all() == []


def test_a_replaced_discovery_adds_no_task(ledger):
    """gap T114: a discovery whose claim another worker took lists nothing more into the run."""
    store, clock = ledger["store"], ledger["clock"]
    store.add_tasks(ledger["lease"], [{"id": str(uuid.uuid4()), "kind": "discover",
                                       "object_key": "discover"}])
    [stalled] = store.claim_tasks("w1")
    clock.now += 61_000
    store.heartbeat(ledger["lease"])
    store.sweep_tasks(stale_after_ms=60_000)
    [taken] = store.claim_tasks("w2")
    item = {"id": str(uuid.uuid4()), "kind": "read", "object_key": "k1"}
    with pytest.raises(LeaseLost):
        store.add_tasks(stalled.lease, [item], stalled)
    assert store.add_tasks(taken.lease, [item], taken) == 1


def test_a_failed_listing_cancels_what_it_had_added(ledger):
    """gap T114: tasks a listing added before it failed are never read: cancelled, unsealed."""
    store = ledger["store"]
    store.add_tasks(ledger["lease"], [{"id": str(uuid.uuid4()), "kind": "discover",
                                       "object_key": "discover"}])
    [discovery] = store.claim_tasks("w1")
    add(ledger, 2)
    store.fail_ledger_run(discovery, "source_root_missing")
    assert sealed(ledger) == [("cancelled", False), ("cancelled", False), ("failed", False)]


def test_a_skipped_start_adds_no_task_and_a_started_one_its_first(ledger):
    """gap T114: a ledger run's discovery is added with the run, in its transaction."""
    store = ledger["store"]
    first = [{"id": str(uuid.uuid4()), "kind": "discover", "object_key": "discover"}]
    skipped, lease = store.start_run(ledger["source_id"], {}, {}, stale_after_ms=STALE,
                                     first_tasks=first)
    assert lease is None and store.task_counts(skipped)["ready"] == 0
    other = store.ensure_source("other", "fs")
    started, lease = store.start_run(other, {}, {}, stale_after_ms=STALE, first_tasks=first)
    assert lease is not None and store.task_counts(started)["ready"] == 1


def test_two_writers_of_one_sources_figures_take_turns(ledger, monkeypatch):
    """gap T131: a source's figures are kept by one writer at a time, the second counting only
    once the first committed, so a writer that counted first cannot commit last and leave older
    figures."""
    store = ledger["store"]
    order = []
    real = store._count_sources

    def counted(conn, ids):
        order.append(threading.current_thread().name)
        return real(conn, ids)

    monkeypatch.setattr(store, "_count_sources", counted)

    def second():
        with store.engine.begin() as other:
            store._keep_summaries(other, [ledger["source_id"]])

    thread = threading.Thread(target=second, name="second")
    with store.engine.begin() as conn:
        store._keep_summaries(conn, [ledger["source_id"]])
        thread.start()
        thread.join(timeout=0.5)  # still waiting for this transaction
        order.append("first committed")
    thread.join(timeout=10)
    assert order == ["MainThread", "first committed", "second"]


def test_two_workers_of_one_run_commit_at_once(ledger):
    """gap T114: a commit checks the run's lease under a shared lock, so two workers' commits do
    not wait on each other; a run taken meanwhile still fences them (other tests)."""
    store = ledger["store"]
    add(ledger, 2)
    first, second = store.claim_tasks("w1", limit=2)
    with store.engine.begin() as conn:
        store._fence_task(conn, first, shared=True)  # a commit in progress holds the lease
        done = threading.Event()

        def commit():
            store.commit_task(second, record("HR/b.txt"), [])
            done.set()

        thread = threading.Thread(target=commit)
        thread.start()
        assert done.wait(5)  # did not wait for the first commit
    thread.join()
