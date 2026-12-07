"""`sources estate` with a database's catalogue figures (gap T139; the scale plan's T1 row,
infra T1): a SQL table's row estimate and the bytes its rows take, read from the catalogue with
no row read, kept apart from listing bytes. Runs on SQLite always (no catalogue: counted, never
guessed) and on PostgreSQL, MySQL, MariaDB, Oracle and SQL Server when their PII_TEST_*_URL is
set (see test_sql_connector.py). Invented values only."""

import sqlalchemy as sa
from test_sql_connector import admin_engine, db_url, env, job  # noqa: F401

from pii_app.connectors.sql import SqlConnector
from pii_app.jobs import estate
from pii_app.jobs.jobs import build_connector

TABLES = ["customers", "settings", "kyc"]  # 300 rows, 1 and 1 (make_db)
ANALYSED = ("postgresql", "mysql", "mariadb")  # both figures after ANALYZE


def _analyse(url: str) -> str:
    engine = admin_engine(url)
    dialect = engine.dialect.name
    with engine.begin() as conn:
        if dialect == "postgresql":
            for name in TABLES:
                conn.execute(sa.text(f'ANALYZE "{name}"'))
        elif dialect in ("mysql", "mariadb"):
            conn.execute(sa.text('ANALYZE TABLE "customers", "settings", "kyc"')).all()
    engine.dispose()
    return dialect


# gap T139: each table's catalogue figures, no row read, apart from listing bytes.
def test_tables_get_their_catalogue_estimate_and_bytes(env, db_url, monkeypatch):  # noqa: F811
    dialect = _analyse(db_url)

    def never(*_args, **_kwargs):
        raise AssertionError("estate must not read rows")

    monkeypatch.setattr(SqlConnector, "scan", never)
    monkeypatch.setattr(SqlConnector, "probe", never)
    row = estate.measure(build_connector(job(env, include=TABLES)), "sql")
    figures = row["catalogue"]
    assert row["complete"] and row["shapes"] == {"table": 3}
    assert figures["asked"] == 3 and figures["unreadable"] == 0
    assert row["sized"] == 0 and row["size_bytes"] == 0  # catalogue bytes never added in
    if dialect == "sqlite":  # no catalogue figures: counted, never guessed
        assert figures["with_rows"] == figures["with_bytes"] == 0
        assert figures["rows"] == figures["bytes"] == 0
    elif dialect in ANALYSED:
        assert figures["with_rows"] == 3 and 280 <= figures["rows"] <= 330  # estimates of 302
        assert figures["with_bytes"] == 3 and figures["bytes"] > 0
    total = estate.total([row])
    assert total["unsized"] == 3 and total["catalogue"]["rows"] == figures["rows"]
