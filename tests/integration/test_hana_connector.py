"""SAP HANA through the SQL connector against a real HANA (gap T104). Skipped unless
PII_TEST_HANA_URL is set and the `hana` extra is installed, e.g.
hana://piitest:pw@hana.internal:30015?encrypt=true&sslValidateCertificate=false
(HANA Cloud: port 443). The user needs CREATE TABLE in its own schema: the tests make their own
tables there, with invented values, and drop them after. tests/unit/test_sql_hana.py covers the
same paths with a fake dialect.
"""

import os
import secrets

import pytest
import sqlalchemy as sa

import pii_app.connectors.sql as sql_mod
from pii_app.connectors.sql import SqlConnector

URL = os.getenv("PII_TEST_HANA_URL")
pytestmark = pytest.mark.skipif(not URL, reason="PII_TEST_HANA_URL not set")


@pytest.fixture
def hana(tmp_path):
    """A column table and a row table of 300 rows each in the user's own schema."""
    pytest.importorskip("sqlalchemy_hana")
    suffix = secrets.token_hex(4)
    meta = sa.MetaData()
    tables = {}
    for kind in ("column", "row"):
        tables[kind] = sa.Table(
            f"pii_t104_{kind}_{suffix}", meta,
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=False),
            sa.Column("email", sa.String(100)), sa.Column("photo", sa.LargeBinary),
            hana_table_type=kind.upper())
    engine = sa.create_engine(URL)
    meta.create_all(engine)
    with engine.begin() as conn:
        for table in tables.values():
            conn.execute(table.insert(), [{"id": i, "email": f"user{i}@example.com",
                                           "photo": b"\x89PNG"} for i in range(1, 301)])
    secret = tmp_path / "hana.url"
    secret.write_text(URL)
    yield secret, {kind: table.name for kind, table in tables.items()}
    meta.drop_all(engine)
    engine.dispose()


def _scan(secret, name, **kwargs):
    connector = SqlConnector(str(secret), include=[name], **kwargs)
    ref = next(iter(connector.list_assets()))
    connector.probe(ref)
    seen: list[str] = []
    sa.event.listen(connector.engine(), "before_cursor_execute",
                    lambda conn, cursor, statement, *rest: seen.append(statement.lower()))
    result = connector.scan(ref)
    connector.close()
    return (*result, seen)


def test_a_hana_table_is_read_with_binary_columns_skipped(hana):
    secret, names = hana
    documents, coverage, extra, _ = _scan(secret, names["column"], mode="full")
    assert coverage == "partial:binary_columns_skipped"
    assert extra["binary_columns_skipped"] == ["photo"] and extra["rows_read"] == 300
    assert "user300@example.com" in "\n".join(s.text for d in documents for s in d.segments)
    _, coverage, extra, _ = _scan(secret, names["column"], mode="metadata_only")
    assert coverage == "metadata_only" and extra["name_based_candidates"]


def test_every_hana_transaction_is_read_only(hana):
    secret, names = hana
    connector = SqlConnector(str(secret))
    with connector.engine().connect() as conn:
        for _ in range(2):  # a new transaction after a rollback is read-only too
            with pytest.raises(sa.exc.SQLAlchemyError):
                conn.execute(sa.text(f"DELETE FROM {names['column']}"))
            conn.rollback()
    connector.close()
    engine = sa.create_engine(URL)
    with engine.connect() as conn:
        assert conn.execute(sa.text(f"SELECT COUNT(*) FROM {names['column']}")).scalar_one() == 300
    engine.dispose()


@pytest.mark.parametrize("kind, sampled_by", [("column", "tablesample system"),
                                              ("row", "where rand() <")])
def test_a_large_hana_table_is_estimated_not_counted(hana, monkeypatch, kind, sampled_by):
    secret, names = hana
    monkeypatch.setattr(sql_mod, "EXACT_COUNT_LIMIT", 100)
    _, coverage, extra, seen = _scan(secret, names[kind], sample_rows=50)
    assert extra["rows_total_estimated"] is True, "M_TABLES not readable by the test user?"
    assert not any("count(" in s for s in seen)
    random_reads = [s for s in seen if "order by rand()" in s]
    assert random_reads and all(sampled_by in s for s in random_reads)
    assert coverage == f"sampled:{extra['rows_read']}/~{extra['rows_total']}"
