"""ui ET4 (ui eng D23, D6): "Delete Scan Files Now" only when idle, and the retention
sweep. Invented values only."""

import pytest
import sqlalchemy as sa
from test_worker import EMAIL_TEXT, make_scan, make_worker

from pii_app.pipeline import Pipeline
from pii_app.store import store as store_mod
from pii_app.store.retention import RETENTION_ACTOR, delete_scan_files, sweep
from pii_app.store.storage import EncryptedStorage
from pii_app.store.store import STOP_NOW, Store, StoreError
from pii_app.transform.redaction_service import RedactionService

DAY_MS = 86_400_000


@pytest.fixture
def env(tmp_path):
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    now = {"ms": 1_000_000_000_000}
    store = Store(url, clock=lambda: now["ms"])
    storage = EncryptedStorage(tmp_path / "data", bytes(range(32)))
    yield store, storage, now
    store.close()


def scanned(store, storage):
    scan_id = make_scan(store, storage, [EMAIL_TEXT])
    make_worker(store, storage).run_once()
    return scan_id


def redacted(store, storage, scan_id):
    svc = RedactionService(store, storage, Pipeline())
    svc.approve(scan_id, "alex", "label", store.snapshot_hashes(scan_id, "label"), {})
    svc.run_once()
    return svc


def count(store, table):
    with store.engine.connect() as conn:
        return conn.execute(sa.select(sa.func.count()).select_from(table)).scalar()


def test_delete_removes_files_positions_and_outputs_but_keeps_the_audit(env):
    store, storage, _now = env
    scan_id = scanned(store, storage)
    svc = redacted(store, storage, scan_id)
    assert count(store, store_mod.occurrences) == 1

    delete_scan_files(store, storage, scan_id, "user_request")
    assert scan_id not in storage.scan_ids()
    assert store.get_scan(scan_id)["files_state"] == "deleted"
    assert count(store, store_mod.occurrences) == 0
    assert count(store, store_mod.approval_items) == 0
    assert count(store, store_mod.approvals) == 1  # who approved what, and when
    assert all(f["output_key"] is None for f in svc.outputs(scan_id)["files"])

    for call in (lambda: delete_scan_files(store, storage, scan_id, "again"),
                 lambda: store.requeue_scan(scan_id, {}, "c"),
                 lambda: svc.approve(scan_id, "alex", "label",
                                     store.snapshot_hashes(scan_id, "label"), {})):
        with pytest.raises(StoreError):
            call()


def test_delete_is_refused_while_the_scan_works(env):
    store, storage, _now = env
    queued = make_scan(store, storage, [EMAIL_TEXT])
    with pytest.raises(StoreError) as error:
        delete_scan_files(store, storage, queued, "user_request")
    assert error.value.code == "scan_busy"

    store.claim_next_scan({}, 60_000)  # running: the worker holds the lease
    with pytest.raises(StoreError) as error:
        delete_scan_files(store, storage, queued, "user_request")
    assert error.value.code == "scan_busy"
    assert store.get_scan(queued)["state"] == "running"
    assert store.get_scan(queued)["files_state"] == "present"
    assert queued in storage.scan_ids()


# Regression: begin_delete checked for queued redaction runs before locking the
# scan row, so on Postgres an approval committing in between let the delete go
# ahead and its redaction write an output that survived. record_approval locks
# the row; delete must too, before the check. (SQLite serialises writers anyway,
# so this asserts the lock order.) Found by /review on 2026-11-14 (PR #1).
def test_delete_locks_the_scan_row_before_checking_for_redactions(env):
    from sqlalchemy import event

    store, storage, _now = env
    scan_id = scanned(store, storage)
    seen = []

    @event.listens_for(store.engine, "before_execute")
    def record(_conn, clause, *_args):
        table = getattr(getattr(clause, "table", None), "name", None)
        froms = [getattr(f, "name", None) for f in getattr(clause, "get_final_froms", lambda: [])()]
        if getattr(clause, "_for_update_arg", None) is not None and "scans" in froms:
            seen.append("lock scans")
        elif "redaction_runs" in froms:
            seen.append("check redactions")
        elif table == "scans" and clause.is_dml:
            seen.append("update scans")

    delete_scan_files(store, storage, scan_id, "user_request")
    event.remove(store.engine, "before_execute", record)
    assert seen[:3] == ["lock scans", "check redactions", "update scans"]


def test_delete_is_refused_while_a_redaction_is_queued(env):
    store, storage, _now = env
    scan_id = scanned(store, storage)
    RedactionService(store, storage, Pipeline()).approve(
        scan_id, "alex", "label", store.snapshot_hashes(scan_id, "label"), {})
    with pytest.raises(StoreError) as error:
        delete_scan_files(store, storage, scan_id, "user_request")
    assert error.value.code == "scan_busy"


def test_deleting_a_paused_scan_stops_it(env):
    store, storage, _now = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    _scan, lease = store.claim_next_scan({}, 60_000)
    store.release_scan(lease, scan_id, "paused")
    delete_scan_files(store, storage, scan_id, "user_request")
    scan = store.get_scan(scan_id)
    assert (scan["state"], scan["files_state"]) == ("stopped", "deleted")
    assert {f["stage"] for f in store.list_scan_files(scan_id)} == {"not_scanned"}
    with pytest.raises(StoreError):
        store.request_control(scan_id, "resume")


def test_a_failed_removal_is_finished_later(env, monkeypatch):
    store, storage, _now = env
    scan_id = scanned(store, storage)

    def broken(_scan_id):
        raise OSError("disk")

    monkeypatch.setattr(storage, "delete_scan", broken)
    with pytest.raises(OSError):
        delete_scan_files(store, storage, scan_id, "user_request")
    assert store.get_scan(scan_id)["files_state"] == "deleting"
    with pytest.raises(StoreError):  # no new uploads or queueing meanwhile
        store.requeue_scan(scan_id, {}, "c")
    monkeypatch.undo()
    delete_scan_files(store, storage, scan_id, "retry")
    assert store.get_scan(scan_id)["files_state"] == "deleted"


# Regression: an OSError from one removal escaped sweep and ended the worker loop.
# Found by /review on 2026-11-14 (PR #1).
def test_sweep_keeps_going_after_a_failed_removal(env, monkeypatch):
    store, storage, now = env
    first, second = scanned(store, storage), scanned(store, storage)
    real = storage.delete_scan

    def broken_for_first(scan_id):
        if scan_id == first:
            raise OSError("disk")
        real(scan_id)

    monkeypatch.setattr(storage, "delete_scan", broken_for_first)
    now["ms"] += 8 * DAY_MS
    counts = sweep(store, storage)  # must not raise
    # A disk failure is counted as "failed", not "busy" (2026-11-16 /review of PR #2).
    assert counts["deleted"] == 1 and counts["failed"] == 1 and counts["busy"] == 0
    assert store.get_scan(first)["files_state"] == "deleting"  # finished next sweep
    assert store.get_scan(second)["files_state"] == "deleted"
    monkeypatch.undo()
    sweep(store, storage)
    assert store.get_scan(first)["files_state"] == "deleted"


# Regression: one orphan folder that couldn't be removed raised out of sweep and
# left the other orphans for later. Found by the re-review on 2026-11-14 (PR #1).
def test_sweep_removes_other_orphans_when_one_fails(env, monkeypatch):
    store, storage, _now = env
    bad, good = "00000000-0000-4000-8000-000000000001", "00000000-0000-4000-8000-000000000002"
    for scan_id in (bad, good):
        with storage.writer(scan_id) as writer:
            writer.write(b"left behind")
    real = storage.delete_scan

    def broken_for_bad(scan_id):
        if scan_id == bad:
            raise OSError("disk")
        real(scan_id)

    monkeypatch.setattr(storage, "delete_scan", broken_for_bad)
    counts = sweep(store, storage)  # must not raise
    assert counts["orphans"] == 1
    assert good not in storage.scan_ids() and bad in storage.scan_ids()  # retried next sweep


# PRD U8
def test_sweep_deletes_expired_scans_and_orphans(env):
    store, storage, now = env
    old = scanned(store, storage)
    now["ms"] += 3 * DAY_MS
    fresh = scanned(store, storage)
    working = make_scan(store, storage, [EMAIL_TEXT])  # queued
    with storage.writer("00000000-0000-4000-8000-000000000000") as writer:
        writer.write(b"left behind")

    now["ms"] += 5 * DAY_MS  # old and working are past 7 days; fresh is not
    counts = sweep(store, storage)
    assert counts == {"deleted": 1, "stopping": 0, "busy": 0, "failed": 0, "orphans": 1}
    assert store.get_scan(old)["files_state"] == "deleted"
    assert store.get_scan(fresh)["files_state"] == "present"
    assert "00000000-0000-4000-8000-000000000000" not in storage.scan_ids()
    # The queued scan was created at day 3 too: its expiry is day 10.
    now["ms"] += 3 * DAY_MS
    assert sweep(store, storage)["stopping"] == 0  # queued stops at once...
    assert store.get_scan(working)["files_state"] == "deleted"


def test_sweep_stops_a_running_expired_scan_first(env):
    store, storage, now = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT])
    store.claim_next_scan({}, 60_000)
    now["ms"] += 8 * DAY_MS
    assert sweep(store, storage)["stopping"] == 1
    # Review of PR #9: a system stop, so the worker ends the file in hand at once.
    assert store.scan_control(scan_id) == STOP_NOW
    assert store.get_scan(scan_id)["files_state"] == "present"
    # A later sweep, still stopping: nothing changes and nothing fails.
    assert sweep(store, storage)["stopping"] == 1
    assert (store.get_scan(scan_id)["state"], store.scan_control(scan_id)) == ("stopping", STOP_NOW)
    # Recorded once, with the sweep as the actor; a repeat changes nothing and records nothing.
    assert [(e["action"], e["actor"]) for e in store.scan_events(scan_id)][-1] == (
        "stop_requested", RETENTION_ACTOR)
    assert sum(e["action"] == "stop_requested" for e in store.scan_events(scan_id)) == 1


# Decided 2026-11-14 (PR #1 review): upload names are masked by pattern rules only,
# so a person's name can remain; after the files are deleted, no upload-time name
# survives: every file becomes "File N" (with its type), in the rows and in the
# saved Results snapshot.
def test_deleting_files_replaces_their_names(env):
    from pii_app.transform.results import results

    store, storage, _now = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    make_worker(store, storage).run_once()
    with store.engine.begin() as conn:
        conn.execute(store_mod.scan_files.update()
                     .where(store_mod.scan_files.c.scan_id == scan_id)
                     .values(display_name="Payroll for Asha Rao.txt"))
    delete_scan_files(store, storage, scan_id, "user_request")

    assert [f["display_name"] for f in store.list_scan_files(scan_id)] == ["File 1.txt",
                                                                           "File 2.txt"]
    shown = results(store, scan_id)
    assert shown["from_snapshot"] is True
    assert [f["name"] for f in shown["files"]] == ["File 1.txt", "File 2.txt"]
    with store.engine.connect() as conn:
        everything = repr(conn.execute(sa.select(store_mod.scans, store_mod.scan_files)
                                       .join(store_mod.scan_files)).all())
    assert "Asha" not in everything
