"""One object's findings written in bounded statements (gap T119; infra R22, the scale plan's
row 6): inserts and updates of at most FINDINGS_BATCH rows each, all in the object's one
transaction, with the same rows as one statement would write; a commit replayed adds no row.

Runs on SQLite always, and on Postgres when PII_TEST_POSTGRES_URL is set."""
# ruff: noqa: F811 (test_store's fixtures, taken by name)

import pytest
import sqlalchemy as sa
from test_store import asset, clock, finding, start, store, url  # noqa: F401 (fixtures)

from pii_app.store import store as store_mod


@pytest.fixture
def statements(store, monkeypatch):
    """Rows per INSERT or UPDATE of findings, as each statement was sent."""
    monkeypatch.setattr(store_mod, "FINDINGS_BATCH", 3)
    sizes: list[tuple[str, int]] = []

    def seen(conn, clause, multiparams, params, options):
        if getattr(clause, "table", None) is store_mod.findings and clause.is_dml:
            kind = "insert" if clause.is_insert else "update" if clause.is_update else "other"
            sizes.append((kind, len(multiparams) if multiparams else 1))

    sa.event.listen(store.engine, "before_execute", seen)
    yield sizes
    sa.event.remove(store.engine, "before_execute", seen)


def ten(detector="rules"):
    return [finding(digest=f"d{i}", detector=detector) for i in range(10)]


def rows(store, source_id):
    return {r.value_digest: (r.id, tuple(r.detectors)) for r in store.findings_for_source(source_id)}


def test_a_large_object_is_inserted_in_bounded_statements(store, statements):
    source_id = store.ensure_source("share", "fs")
    _, lease = start(store, source_id)
    result = store.record_asset(lease, asset(), ten())
    inserts = [n for kind, n in statements if kind == "insert"]
    assert inserts == [3, 3, 3, 1]
    assert len(result["new_finding_ids"]) == 10
    assert sorted(rows(store, source_id)) == sorted(f"d{i}" for i in range(10))


def test_a_reread_updates_every_row_in_bounded_statements(store, statements):
    source_id = store.ensure_source("share", "fs")
    _, lease = start(store, source_id)
    store.record_asset(lease, asset(), ten())
    store.finish_run(lease, "completed", {})
    before = rows(store, source_id)
    statements.clear()
    _, lease = start(store, source_id)
    result = store.record_asset(lease, asset(), ten(detector="gliner2"))
    assert [n for kind, n in statements if kind == "update"] == [3, 3, 3, 1]
    assert [kind for kind, _ in statements].count("insert") == 0
    assert result["new_finding_ids"] == []
    after = rows(store, source_id)
    assert {d: i for d, (i, _) in after.items()} == {d: i for d, (i, _) in before.items()}
    assert {dets for _, dets in after.values()} == {("gliner2", "rules")}


def test_a_replayed_commit_adds_no_row(store, statements):  # infra R22: no double count
    source_id = store.ensure_source("share", "fs")
    _, lease = start(store, source_id)
    store.record_asset(lease, asset(), ten())
    first = rows(store, source_id)
    again = store.record_asset(lease, asset(), ten())
    assert again["new_finding_ids"] == []
    assert rows(store, source_id) == first


def test_a_failure_in_a_later_batch_writes_none_of_the_object(store, monkeypatch):
    """The batches share the object's transaction: one that fails leaves no row behind."""
    monkeypatch.setattr(store_mod, "FINDINGS_BATCH", 3)
    source_id = store.ensure_source("share", "fs")
    _, lease = start(store, source_id)
    sent = {"n": 0}

    def fail_third(conn, clause, multiparams, params, options):
        if getattr(clause, "table", None) is store_mod.findings and clause.is_insert:
            sent["n"] += 1
            if sent["n"] == 3:
                raise RuntimeError("store_went_away")

    sa.event.listen(store.engine, "before_execute", fail_third)
    try:
        with pytest.raises(RuntimeError, match="store_went_away"):
            store.record_asset(lease, asset(), ten())
    finally:
        sa.event.remove(store.engine, "before_execute", fail_third)
    assert rows(store, source_id) == {}
    assert store.assets_for_source(source_id) == []
