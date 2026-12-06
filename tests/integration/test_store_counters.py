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
