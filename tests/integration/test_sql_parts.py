"""A table too large for one read, read in key ranges (gap T115; the scale plan's S5a). Each part
is at most MAX_CELLS cells in its own short transaction and committed on its own; while parts
remain the table's coverage is reading:k/n, so what earlier reads found stays unverified, and the
last part retires what no part saw again. Runs on SQLite always and on PostgreSQL, MySQL, MariaDB,
Oracle and SQL Server when their PII_TEST_*_URL is set (see test_sql_connector.py). Invented
values only."""

import datetime
import os
import tracemalloc
import warnings

import pytest
import sqlalchemy as sa
from test_sql_connector import admin_engine, assets, db_url, env, job, quoted, run, settle  # noqa: F401

import pii_app.connectors.sql as sql_mod
from pii_app.connectors.sql import SqlConnector, TableParts, part_key
from pii_app.extract import core
from pii_app.jobs.diff import finding_status
from pii_app.schema import Anchor, Fingerprint, StoredFinding
from pii_app.store import store as store_mod
from pii_app.store.store import AssetRecord, Store


def findings(env, j):  # noqa: F811
    by_locator, source_id = assets(env, j)
    customers = by_locator["customers"]
    return customers, {(f.structural_path, f.entity, f.value_digest)
                       for f in env["store"].findings_for_source(source_id)
                       if f.asset_id == customers.id}


def test_a_table_over_the_cap_is_read_in_parts_and_finds_what_one_read_finds(env, monkeypatch):  # noqa: F811
    whole = job(env, mode="full", include=["customers"])
    assert run(env, whole).status == "completed"
    monkeypatch.setattr(sql_mod, "MAX_CELLS", 44)  # 4 text columns and the header: 10 rows a part
    parted = job(env, mode="full", include=["customers"])
    outcome = run(env, parted)
    assert outcome.status == "completed" and outcome.summary["failures"] == {}
    one, found_once = findings(env, whole)
    parts, found_in_parts = findings(env, parted)
    assert found_in_parts == found_once and found_once
    assert (parts.coverage, parts.tier) == (one.coverage, one.tier)
    assert parts.coverage == "partial:binary_columns_skipped"  # the photo column, as one read
    meta = parts.asset_metadata
    assert meta["rows_read"] == 300 and meta["snapshot"] is False
    # sap R11: every part's rows without a record identity, summed (not the last part's 0)
    assert meta["records_without_identity"] == 300
    assert meta["read_in_parts"] == 31  # 30 full parts, then one that finds nothing more
    assert meta["column_entities"] == one.asset_metadata["column_entities"]
    assert outcome.summary["new_findings"] == len(found_in_parts)  # each value once, not a part


def test_while_parts_remain_earlier_findings_are_unverified_never_gone(env, monkeypatch):  # noqa: F811
    j = job(env, mode="full", include=["customers"])
    run(env, j)
    _, before = findings(env, j)
    seen = []
    real = Store.record_asset

    def watch(self, lease, asset, stored, *args, **kwargs):
        result = real(self, lease, asset, stored, *args, **kwargs)
        if asset.coverage.startswith("reading:"):
            customers = assets(env, j)[0]["customers"]
            seen.append((asset.coverage, {finding_status(f, customers, set())
                                          for f in self.findings_for_source(lease.source_id)}))
        return result

    monkeypatch.setattr(Store, "record_asset", watch)
    monkeypatch.setattr(sql_mod, "MAX_CELLS", 404)  # 100 rows a part
    run(env, j)
    # sap R20: the third part is not the last (an empty fourth ends the read), so never 3/3
    assert [coverage for coverage, _ in seen] == ["reading:1/3", "reading:2/3", "reading:3/4"]
    assert all(statuses == {"unverified"} for _, statuses in seen)
    customers, after = findings(env, j)
    assert after == before
    assert {finding_status(f, customers, set())
            for f in env["store"].findings_for_source(assets(env, j)[1])} == {"current"}


def test_the_last_part_retires_values_no_part_saw_again(env, db_url, monkeypatch):  # noqa: F811
    monkeypatch.setattr(sql_mod, "MAX_CELLS", 404)
    j = job(env, mode="full", include=["customers"])
    run(env, j)
    engine = admin_engine(db_url)
    with engine.begin() as conn:
        conn.execute(sa.text(f"UPDATE {quoted(db_url, 'customers')} SET email = 'none' "
                             "WHERE id <= 50"))
    engine.dispose()
    settle(db_url)
    run(env, j)
    customers = assets(env, j)[0]["customers"]
    statuses = {}
    for f in env["store"].findings_for_source(assets(env, j)[1]):
        if f.asset_id == customers.id and f.entity == "EMAIL":
            statuses[finding_status(f, customers, set())] = \
                statuses.get(finding_status(f, customers, set()), 0) + 1
    assert statuses == {"current": 250, "not_detected": 50}


def test_a_part_that_fails_fails_the_table_and_keeps_what_was_written(env, monkeypatch):  # noqa: F811
    j = job(env, mode="full", include=["customers"])
    run(env, j)
    monkeypatch.setattr(sql_mod, "MAX_CELLS", 404)
    real = sql_mod.TableParts.__iter__

    def two_then_fail(self):
        for part in real(self):
            if part.number == 3:
                raise sql_mod.AssetReadError("sql_read_failed")
            yield part

    monkeypatch.setattr(sql_mod.TableParts, "__iter__", two_then_fail)
    outcome = run(env, j)
    assert outcome.summary["failures"] == {"sql_read_failed": 1}
    customers, _ = findings(env, j)
    assert customers.coverage == "failed:sql_read_failed"
    assert customers.tier in ("RESTRICTED", "CONFIDENTIAL")  # never lowered by a failed read
    statuses = {finding_status(f, customers, set())
                for f in env["store"].findings_for_source(assets(env, j)[1])
                if f.asset_id == customers.id}
    assert statuses == {"unverified"}


def test_a_composite_key_is_read_once_in_order(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'pairs.db'}"
    engine = sa.create_engine(url)
    meta = sa.MetaData()
    pairs = sa.Table("pairs", meta, sa.Column("a", sa.Integer, primary_key=True),
                     sa.Column("b", sa.String(5), primary_key=True), sa.Column("v", sa.String(20)))
    meta.create_all(engine)
    with engine.begin() as conn:
        conn.execute(pairs.insert(), [{"a": a, "b": f"k{b}", "v": f"v{a}-{b}"}
                                      for a in range(5) for b in range(5)])
    engine.dispose()
    secret = tmp_path / "db.url"
    secret.write_text(url)
    monkeypatch.setattr(sql_mod, "MAX_CELLS", 12)  # 3 text columns and the header: 3 rows a part
    connector = SqlConnector(str(secret), mode="full")
    [ref] = connector.list_assets()
    parts, coverage, _ = connector.scan(ref)
    assert isinstance(parts, TableParts)
    read = [line[3:] for part in parts for document in part.documents
            for segment in document.segments for line in segment.text.splitlines()
            if line.startswith("v: ")]
    connector.close()
    assert coverage == "full"
    assert sorted(read) == sorted(f"v{a}-{b}" for a in range(5) for b in range(5))
    assert len(read) == len(set(read)) == 25


def test_the_key_is_the_primary_key_else_a_unique_key_with_no_nulls():
    meta = sa.MetaData()
    with_pk = sa.Table("a", meta, sa.Column("id", sa.Integer, primary_key=True),
                       sa.Column("code", sa.String(5), nullable=False, unique=True))
    unique = sa.Table("b", meta, sa.Column("code", sa.String(5), nullable=False),
                      sa.Column("other", sa.String(5)), sa.UniqueConstraint("code"))
    nullable = sa.Table("c", meta, sa.Column("code", sa.String(5), nullable=True),
                        sa.UniqueConstraint("code"))
    indexed = sa.Table("d", meta, sa.Column("x", sa.Integer, nullable=False),
                       sa.Column("y", sa.Integer, nullable=False),
                       sa.Index("ix_d", "x", "y", unique=True))
    assert [c.name for c in part_key(with_pk)] == ["id"]
    assert [c.name for c in part_key(unique)] == ["code"]
    assert part_key(nullable) is None  # a NULL key is never after the last one read
    assert [c.name for c in part_key(indexed)] == ["x", "y"]


def test_a_partial_or_expression_unique_index_is_no_key(db_url):  # noqa: F811
    """gap T115: unique only WHERE ..., or unique on an expression, lets a column repeat: keyset
    parts would skip rows sharing a value. Reflected from the database, as a scan sees it."""
    engine = admin_engine(db_url)
    if engine.dialect.name not in ("sqlite", "postgresql"):
        engine.dispose()
        pytest.skip("partial indexes reflected on SQLite and PostgreSQL")
    with engine.begin() as conn:
        for name in ("partial_u", "expr_u"):
            conn.execute(sa.text(f"DROP TABLE IF EXISTS {name}"))
        conn.execute(sa.text("CREATE TABLE partial_u (code VARCHAR(5) NOT NULL, "
                             "active INTEGER NOT NULL)"))
        conn.execute(sa.text("CREATE UNIQUE INDEX ix_partial_u ON partial_u (code) "
                             "WHERE active = 1"))
        conn.execute(sa.text("CREATE TABLE expr_u (code VARCHAR(5) NOT NULL, "
                             "n VARCHAR(5) NOT NULL)"))
        conn.execute(sa.text("CREATE UNIQUE INDEX ix_expr_u ON expr_u (lower(n), code)"))
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", sa.exc.SAWarning)  # SQLite skips expression indexes
            meta = sa.MetaData()
            partial = sa.Table("partial_u", meta, autoload_with=engine)
            expression = sa.Table("expr_u", meta, autoload_with=engine)
        assert part_key(partial) is None
        assert part_key(expression) is None
    finally:
        with engine.begin() as conn:
            for name in ("partial_u", "expr_u"):
                conn.execute(sa.text(f"DROP TABLE IF EXISTS {name}"))
        engine.dispose()


def test_a_part_with_its_header_never_passes_the_cell_cap():
    for width in (1, 2, 3, 4, 7, 10, 1000):
        parts = TableParts(None, None, [None] * width, [], 0, "full", {})  # type: ignore[arg-type]
        assert (parts.size + 1) * width <= core.MAX_CELLS  # table_segments counts the header


def test_a_value_seen_in_two_parts_keeps_its_highest_score(tmp_path):
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    source_id = store.ensure_source("db", "sql")
    _run_id, lease = store.start_run(source_id, {}, {}, stale_after_ms=60_000)

    def found(score, validation):
        return StoredFinding(
            segment_id="s1", start=0, end=4, entity="PERSON", detector="gliner2", score=score,
            id="x", anchor=Anchor(path="sql/row/2"), internal_label="CONFIDENTIAL",
            mappings=[], structural_path="sql/name", validation=validation,
            fingerprint=Fingerprint(key_id="k1", normalization_version="1", digest="d" * 64))

    def record(coverage):
        return AssetRecord(locator="t", asset_digest="", scan_config_hash="h",
                           coverage=coverage, tier="CONFIDENTIAL", metadata={})

    store.record_asset(lease, record("reading:1/2"), [found(0.9, "context_accepted")])
    store.record_asset(lease, record("full"), [found(0.6, "needs_review")])
    [row] = store.findings_for_source(source_id)
    assert (row.score, row.validation) == (0.9, "context_accepted")
    store.close()


@pytest.mark.parametrize("rows", [120_000])
def test_a_table_past_a_million_cells_is_read_in_bounded_memory(env, db_url, monkeypatch, rows):  # noqa: F811
    """The S5 proof with the real limits, on the Docker servers (about 90 s a server). Measured
    on SQLite 2026-12-05: a peak of 38 MB for 1.08 M cells and again for 2.16 M (parts of 5,000
    rows); one read of 1.08 M cells, 451 MB."""
    if db_url.startswith("sqlite"):
        pytest.skip("the million-cell proof runs on the database servers")
    if os.getenv("CI"):
        # over 12 minutes under coverage on a CI runner, past the job's 20-minute limit
        pytest.skip("the million-cell proof runs on the Docker servers, not in CI")
    engine = admin_engine(db_url)
    meta = sa.MetaData()
    big = sa.Table("big", meta, sa.Column("id", sa.Integer, primary_key=True,
                                          autoincrement=False),
                   *[sa.Column(f"c{i}", sa.String(20)) for i in range(8)])
    meta.drop_all(engine)
    meta.create_all(engine)
    with engine.begin() as conn:
        for start in range(0, rows, 10_000):
            conn.execute(big.insert(), [{"id": i, **{f"c{c}": f"item {i} {c}" for c in range(8)}}
                                        for i in range(start, start + 10_000)])
    engine.dispose()
    settle(db_url)
    try:
        j = job(env, mode="full", include=["big"])  # the real MAX_CELLS and PART_CELLS
        tracemalloc.start()
        try:
            outcome = run(env, j)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        assert outcome.status == "completed" and outcome.summary["failures"] == {}
        table = assets(env, j)[0]["big"]
        assert rows * 9 > 1_000_000  # past the one-read cap
        assert table.coverage == "full" and table.asset_metadata["rows_read"] == rows
        size = sql_mod.PART_CELLS // 9 - 1
        assert table.asset_metadata["read_in_parts"] == rows // size + 1
        # a part at a time: the whole table's rows and documents would be several hundred MB
        assert peak < 120_000_000, peak
    finally:
        engine = admin_engine(db_url)
        with engine.begin() as conn:
            conn.execute(sa.text(f"DROP TABLE IF EXISTS {quoted(db_url, 'big')}"))
        engine.dispose()


def test_a_table_read_in_parts_counts_its_rows_for_a_column_retention_rule(env, db_url, monkeypatch):  # noqa: F811
    """A column-clock retention rule on a table read in parts: each part's dated rows are
    summed, and the part counters (rows read) are kept beside them (gap T115)."""
    engine = admin_engine(db_url)
    with engine.begin() as conn:
        conn.execute(sa.text(f"DELETE FROM {quoted(db_url, 'kyc')}"))
        for i in range(1, 41):
            conn.execute(sa.text(f'INSERT INTO {quoted(db_url, "kyc")} (id, aadhaar_no, '
                                 f'{quoted(db_url, "customerEmail")}, created_at) '
                                 "VALUES (:i, 'none', :e, :c)"),
                         {"i": i, "e": f"u{i}@example.com",
                          "c": datetime.datetime(2001, 1, 1) if i <= 10
                          else datetime.datetime.now()})
    engine.dispose()
    settle(db_url)
    rules = env["tmp"] / "rules.yaml"
    rules.write_text("version: 1\nrules:\n  - name: kyc-1y\n    keep_days: 365\n"
                     "    clock: column:created_at\n")
    monkeypatch.setattr(sql_mod, "MAX_CELLS", 44)  # several parts of the 40 rows
    j = job(env, mode="full", include=["kyc"])
    j = j.model_copy(update={"retention_rules_ref": str(rules)})
    outcome = run(env, j)
    assert outcome.status == "completed" and outcome.summary["failures"] == {}
    kyc = assets(env, j)[0]["kyc"]
    assert kyc.asset_metadata["read_in_parts"] > 1
    assert kyc.asset_metadata["rows_read"] == 40
    assert kyc.asset_metadata["retention_rows"] == {"kyc-1y": {"rows_over": 10, "rows_dated": 40}}


# gap T115: a key of several columns is paged with a >= on its first column too, so the database
# reads a range of the key's index; the rows after the last key are the same.
def test_a_composite_keys_next_part_starts_at_a_range_of_its_first_column():
    meta = sa.MetaData()
    t = sa.Table("t", meta, sa.Column("a", sa.Integer), sa.Column("b", sa.Integer))
    one = str(sql_mod.after([t.c.a], (5,)).compile(compile_kwargs={"literal_binds": True}))
    both = str(sql_mod.after([t.c.a, t.c.b], (5, 7)).compile(
        compile_kwargs={"literal_binds": True}))
    assert one == "t.a > 5"
    assert both.startswith("t.a >= 5 AND (t.a > 5 OR t.a = 5 AND t.b > 7)")
    engine = sa.create_engine("sqlite://")
    meta.create_all(engine)
    with engine.begin() as conn:
        conn.execute(t.insert(), [{"a": a, "b": b} for a in range(4, 8) for b in range(6, 9)])
        rows = conn.execute(sa.select(t).where(sql_mod.after([t.c.a, t.c.b], (5, 7)))
                            .order_by(t.c.a, t.c.b)).all()
    assert rows[0] == (5, 8) and len(rows) == 1 + 3 + 3


# A failing statement's error never carries its values: a source table's key, a stored path.
def test_database_errors_carry_no_values(tmp_path):
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    with pytest.raises(sa.exc.IntegrityError) as error, store.engine.begin() as conn:
        conn.execute(store_mod.sources.insert().values(id="s", name=None, kind="marker-value"))
    assert "marker-value" not in str(error.value)
    store.close()
