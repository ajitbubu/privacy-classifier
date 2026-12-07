"""Counts past 32 bits (gap T141; infra T15, R33: "counts above 2 to the power of 31, and values
above 2 to the power of 53 through storage and APIs without rounding"): a run's objects listed and
read and the findings they held, and a source's objects read in its kept figures, are 64-bit in
the store (migration 0045). Runs on SQLite and, with PII_TEST_POSTGRES_URL, on PostgreSQL, where a
32-bit column refused such a count."""

import sqlalchemy as sa
from test_store import ENGINES, clock, start, store, url  # noqa: F401

from pii_app.store import store as store_mod

PAST_31 = 2**31 + 7  # past a 32-bit column
PAST_53 = 2**53 + 1  # past a double's exact integers


# gap T141: a run's progress counts round trip exactly past 2**31 and 2**53.
def test_a_runs_counts_past_32_bits_round_trip(store):  # noqa: F811
    source_id = store.ensure_source("estate", "fs")
    _run_id, lease = start(store, source_id)
    store.run_progress(lease, PAST_31, PAST_31 - 4, PAST_53)
    [row] = [r for r in store.source_runs(0)[0] if r["id"] == lease.run_id]
    assert (row["assets_total"], row["assets_done"], row["findings_found"]) == (
        PAST_31, PAST_31 - 4, PAST_53)
    assert all(type(row[k]) is int for k in ("assets_total", "assets_done", "findings_found"))


# gap T141: a source's kept figures hold an object count past 2**31.
def test_a_sources_kept_figures_hold_counts_past_32_bits(store):  # noqa: F811
    source_id = store.ensure_source("estate", "fs")
    with store.engine.begin() as conn:
        conn.execute(store_mod.source_summaries.insert().values(
            source_id=source_id, assets_scanned=PAST_31, findings=[], first_seen=[],
            computed_ms=1))
    [row] = [s for s in store.scheduled_sources() if s["name"] == "estate"]
    assert row["assets_scanned"] == PAST_31


# gap T141: the columns are 64-bit in the migrated schema on every engine.
def test_the_counters_are_64_bit(url):  # noqa: F811
    store_mod.migrate(url)
    engine = sa.create_engine(url)
    inspector = sa.inspect(engine)
    for table, names in (("runs", ("assets_total", "assets_done", "findings_found")),
                         ("source_summaries", ("assets_scanned",))):
        types = {c["name"]: c["type"] for c in inspector.get_columns(table)}
        for name in names:
            assert isinstance(types[name], sa.BigInteger), (table, name)
    engine.dispose()


# gap T141: a store that holds runs migrates. SQLite rebuilds a table to change a column's type
# (copy, DROP, rename); with foreign keys on, the DROP of runs failed whenever a row referred to a
# run (an alert, a task, a scan), so every real SQLite store stayed at 0044 and the code refused it.
# Back down past 0043 (which rebuilds assets, referred to by findings) and up again the same way.
def test_a_store_holding_runs_and_findings_migrates_up_and_down(tmp_path):
    held_url = f"sqlite:///{tmp_path}/held.db"
    store_mod.migrate(held_url, "0044")
    engine = sa.create_engine(held_url)
    with engine.begin() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        conn.exec_driver_sql(
            "insert into sources (id, name, kind, created_ms) values ('s', 'share', 'fs', 1)")
        conn.exec_driver_sql(
            "insert into runs (id, source_id, status, lease_generation, started_ms, job_snapshot,"
            " versions, kind) values ('r', 's', 'completed', 1, 1, '{}', '{}', 'full')")
        conn.exec_driver_sql(
            "insert into alert_events (id, run_id, kind, payload, status, attempts, created_ms)"
            " values ('a', 'r', 'new_findings', '{}', 'pending', 0, 1)")
        conn.exec_driver_sql(
            "insert into assets (id, source_id, locator, coverage, tier, asset_metadata,"
            " last_seen_run_id) values ('x', 's', 'a.txt', 'full', 'CONFIDENTIAL', '{}', 'r')")
        conn.exec_driver_sql(
            "insert into findings (id, asset_id, structural_path, entity, normalization_version,"
            " value_digest, key_id, detectors, internal_label, validation, first_seen_run_id,"
            " last_seen_run_id) values ('f', 'x', '', 'EMAIL', '1', 'd', 'k', '[]', 'CONFIDENTIAL',"
            " 'format_valid', 'r', 'r')")
    engine.dispose()
    assert store_mod.migrate(held_url) == store_mod._head_revision()
    assert store_mod.migrate(held_url, "0042") == "0042"
    assert store_mod.migrate(held_url) == store_mod._head_revision()
    engine = sa.create_engine(held_url)
    with engine.connect() as conn:  # every row kept, every reference whole
        assert conn.exec_driver_sql("select count(*) from alert_events").scalar_one() == 1
        assert conn.exec_driver_sql("select count(*) from findings").scalar_one() == 1
        assert conn.exec_driver_sql("PRAGMA foreign_key_check").first() is None
    engine.dispose()


# gap T131: two writers keep one source's figures at once (a run's end, a reviewer's mark). On
# PostgreSQL a delete then an insert let both insert: the second failed on the source's key.
def test_two_writers_keep_one_sources_figures_at_once(store):  # noqa: F811
    import threading

    if store.engine.dialect.name != "postgresql":
        return  # SQLite takes one writer at a time (BEGIN IMMEDIATE)
    source_id = store.ensure_source("estate", "fs")
    first_kept, errors = threading.Event(), []

    def second():
        first_kept.wait(5)
        try:
            with store.engine.begin() as conn:
                store._keep_summaries(conn, [source_id])
        except Exception as exc:  # noqa: BLE001
            errors.append(type(exc).__name__)

    other = threading.Thread(target=second)
    other.start()
    with store.engine.begin() as conn:
        store._keep_summaries(conn, [source_id])
        first_kept.set()
        other.join(0.5)  # the second waits on this transaction's row
    other.join(5)
    assert errors == []
    with store.engine.connect() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(store_mod.source_summaries)
                            .where(store_mod.source_summaries.c.source_id == source_id)
                            ).scalar_one() == 1
