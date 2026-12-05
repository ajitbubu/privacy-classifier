"""SQL connector (gap T10: sampling A1, metadata-only A9, gap O1, O2). Synthetic data only.

Runs on SQLite always; on PostgreSQL, MySQL, MariaDB and Oracle too when PII_TEST_POSTGRES_URL,
PII_TEST_MYSQL_URL, PII_TEST_MARIADB_URL and PII_TEST_ORACLE_URL are set (gap T57; e.g. mysql:8.4
and mariadb:11 in Docker, mysql+pymysql://root:pw@127.0.0.1:33061/piitest; gap T61: Oracle Free
23ai in Docker, oracle+oracledb://piitest:pw@127.0.0.1:15210/?service_name=FREEPDB1; gap T62:
SQL Server 2022 in Docker with PII_TEST_MSSQL_URL,
mssql+pymssql://sa:pw@127.0.0.1:14330/piitest?encrypt=require, and PII_TEST_MSSQL_CA naming the
CA its certificate was signed by, for the verify tests).
"""

import json
import os
import secrets
import sqlite3
import time
import uuid
import warnings

import pytest
import sqlalchemy as sa

from pii_app.audit.keys import load_keyring
from pii_app.connectors.base import SourceError
from pii_app.connectors.sql import SqlConnector, name_candidates
from pii_app.jobs.diff import finding_status
from pii_app.jobs.jobs import Job, JobConfigError, RunnerConfig, load_job, run_job
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

SETTINGS = Settings(provider="none", ocr=False)
CONFIG = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)
EVIL = 'x"; DROP TABLE customers; --'
EVIL_ORACLE = "x'; DROP TABLE customers; --"  # gap T61: an Oracle quoted name holds no '"'


def is_oracle(url: str) -> bool:
    return url.startswith("oracle")


def settle(url: str) -> None:
    """gap T61: an Oracle read-only transaction refuses a table whose definition changed in the
    last few seconds (ORA-01466); a scan reads it on its next run. The tests wait instead."""
    if is_oracle(url):
        time.sleep(4)


def quoted(url: str, name: str) -> str:
    """A lower-case name as the tables here were created: on Oracle (gap T61) SQLAlchemy writes
    it unquoted, so the database holds it in upper case."""
    return name if is_oracle(url) else f'"{name}"'


def admin_engine(url: str) -> sa.Engine:
    """The tests' own connection. On MySQL and MariaDB (gap T57) with ANSI_QUOTES, so the raw
    SQL here quotes names with double quotes on every engine."""
    if url.startswith("mssql"):  # gap T62: the connector's own options are not pymssql's
        made = sa.engine.make_url(url)
        encrypt = made.query.get("encrypt", "require")
        return sa.create_engine(made.difference_update_query(["encrypt", "tls_ca"]),
                                connect_args={"encryption": "off" if encrypt == "off" else "require"})
    if url.startswith(("mysql", "mariadb")):
        return sa.create_engine(url, connect_args={
            "init_command": "SET SESSION sql_mode = CONCAT(@@sql_mode, ',ANSI_QUOTES')"})
    return sa.create_engine(url)


SERVERS = {"postgres": "PII_TEST_POSTGRES_URL", "mysql": "PII_TEST_MYSQL_URL",
           "mariadb": "PII_TEST_MARIADB_URL", "oracle": "PII_TEST_ORACLE_URL",
           "mssql": "PII_TEST_MSSQL_URL"}


def make_db(url: str, rows: int = 300):
    engine = admin_engine(url)
    evil = EVIL_ORACLE if is_oracle(url) else EVIL
    meta = sa.MetaData()
    customers = sa.Table(
        "customers", meta,
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=False),  # ids given (gap T62)
        sa.Column("email", sa.String(100)),
        sa.Column("phone", sa.String(20)),
        sa.Column("photo", sa.LargeBinary),
        sa.Column(evil, sa.String(50)),
    )
    sa.Table("settings", meta, sa.Column("key", sa.String(20)), sa.Column("value", sa.String(20)))
    sa.Table("kyc", meta, sa.Column("id", sa.Integer, primary_key=True, autoincrement=False),
             sa.Column("aadhaar_no", sa.String(20)), sa.Column("customerEmail", sa.String(50)),
             sa.Column("created_at", sa.DateTime))
    meta.drop_all(engine)
    meta.create_all(engine)
    with engine.begin() as conn:
        conn.execute(customers.insert(), [
            {"id": i, "email": f"user{i}@example.com", "phone": None if i % 10 == 0 else "555-123-4567",
             "photo": b"\x89PNG", evil: "plain"} for i in range(1, rows + 1)])
        conn.execute(sa.text("INSERT INTO settings VALUES ('theme', 'dark')"))
        conn.execute(sa.text("INSERT INTO kyc (id, aadhaar_no, \"customerEmail\") "
                             "VALUES (1, 'not read', 'not read either')"))
    engine.dispose()
    settle(url)


@pytest.fixture(params=["sqlite", "postgres", "mysql", "mariadb", "oracle", "mssql"])
def db_url(request, tmp_path):
    if request.param == "sqlite":
        url = f"sqlite:///{tmp_path / 'source.db'}"
    else:
        base = os.getenv(SERVERS[request.param])
        if not base:
            pytest.skip(f"{SERVERS[request.param]} not set")
        url = base
    make_db(url)
    yield url
    engine = admin_engine(url)  # the CI database is shared with the store tests
    with engine.begin() as conn:
        for name in ("customers", "settings", "kyc", "broken"):
            conn.execute(sa.text(f"DROP VIEW IF EXISTS {quoted(url, name)}" if name == "broken"
                                 else f"DROP TABLE IF EXISTS {quoted(url, name)}"))
    engine.dispose()


@pytest.fixture
def env(tmp_path, db_url):
    secret = tmp_path / "db.url"
    secret.write_text(db_url)
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    store_url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(store_url)
    store = Store(store_url)
    yield {"secret": str(secret), "store": store, "keyring": load_keyring(str(ring)), "tmp": tmp_path}
    store.close()


def job(env, **source):
    return Job.model_validate({"version": 1, "name": f"db{uuid.uuid4().hex[:6]}",
                               "source": {"kind": "sql", "url_secret": env["secret"], **source}})


def run(env, j):
    return run_job(j, store=env["store"], pipeline=Pipeline(), keyring=env["keyring"],
                   settings=SETTINGS, config=CONFIG)


def assets(env, j):
    source_id = env["store"].ensure_source(j.name, "sql")
    return {a.locator: a for a in env["store"].assets_for_source(source_id)}, source_id


# --- sampling (A1, gap O2) -----------------------------------------------------------------


def test_large_table_is_sampled_and_says_so(env):
    j = job(env, sample_rows=50)
    outcome = run(env, j)
    assert outcome.status == "completed"
    by_locator, source_id = assets(env, j)
    customers = by_locator["customers"]
    assert customers.coverage == "sampled:50/300"
    assert customers.asset_metadata["rows_read"] == 50
    findings = env["store"].findings_for_source(source_id)
    assert {f.entity for f in findings if f.asset_id == customers.id} >= {"EMAIL", "PHONE"}
    assert {f.structural_path for f in findings if f.entity == "EMAIL"} == {"sql/email"}


def test_sample_holds_the_newest_rows(env):
    connector = SqlConnector(env["secret"], sample_rows=20)
    ref = next(r for r in connector.list_assets() if r.locator == "customers")
    documents, coverage, extra = connector.scan(ref)
    text = "\n".join(s.text for d in documents for s in d.segments)
    for newest in range(291, 301):  # top half of the sample = highest ids
        assert f"user{newest}@example.com" in text
    assert coverage == "sampled:20/300" and extra["rows_read"] == 20
    connector.close()


def test_small_table_is_read_whole(env):
    j = job(env, include=["settings"])
    run(env, j)
    by_locator, _ = assets(env, j)
    assert by_locator["settings"].coverage == "full"


def test_full_mode_reads_every_row(env):
    j = job(env, mode="full", include=["customers"], sample_rows=10)
    run(env, j)
    customers = assets(env, j)[0]["customers"]
    # Every row was read, but the photo column was not: never "full".
    assert customers.coverage == "partial:binary_columns_skipped"
    assert customers.asset_metadata["rows_read"] == 300


def test_sampled_findings_are_never_reported_as_gone(env):
    j = job(env, sample_rows=50, include=["customers"])
    run(env, j)
    run(env, j)
    by_locator, source_id = assets(env, j)
    customers = by_locator["customers"]
    statuses = {finding_status(f, customers, set())
                for f in env["store"].findings_for_source(source_id) if f.asset_id == customers.id}
    assert statuses == {"unverified"}


def test_tables_are_read_again_every_run(env):
    j = job(env, include=["settings"])
    run(env, j)
    second = run(env, j)
    assert second.summary["assets"] == {"scanned": 1}


# --- columns ------------------------------------------------------------------------


def test_binary_columns_are_skipped_and_listed(env):
    j = job(env, include=["customers"], sample_rows=10)
    run(env, j)
    meta = assets(env, j)[0]["customers"].asset_metadata
    assert meta["binary_columns_skipped"] == ["photo"]
    assert meta["null_cells"] > 0  # NULL phones are counted, not scanned


def test_hostile_column_name_is_quoted_not_executed(env, db_url):
    j = job(env, include=["customers"], sample_rows=10)
    assert run(env, j).status == "completed"
    engine = admin_engine(db_url)
    assert "customers" in sa.inspect(engine).get_table_names()
    engine.dispose()


def test_connection_is_read_only(env):
    connector = SqlConnector(env["secret"])
    with pytest.raises(sa.exc.SQLAlchemyError):
        with connector.engine().begin() as conn:
            conn.execute(sa.text("DELETE FROM settings"))
    if connector.engine().dialect.name == "postgresql":  # set at connect, not undone
        with connector.engine().connect() as conn:
            assert conn.execute(sa.text("SHOW statement_timeout")).scalar_one() == "1min"
    connector.close()


# --- metadata only (A9) ----------------------------------------------------------------


def test_metadata_only_reads_names_not_values(env):
    j = job(env, mode="metadata_only", include=["kyc"])
    outcome = run(env, j)
    by_locator, source_id = assets(env, j)
    kyc = by_locator["kyc"]
    assert kyc.coverage == "metadata_only"
    assert kyc.tier == "NAME_BASED_CANDIDATE"
    assert {(c["column"], c["entity"]) for c in kyc.asset_metadata["name_based_candidates"]} == {
        ("aadhaar_no", "IN_AADHAAR"), ("customerEmail", "EMAIL")}
    assert env["store"].findings_for_source(source_id) == []  # never a detection
    assert outcome.summary["new_findings"] == 0


@pytest.mark.parametrize("column,entity", [
    ("pan_no", "IN_PAN"), ("PAN", "IN_PAN"), ("mobileNumber", "PHONE"), ("dob", "DATE_OF_BIRTH"),
    ("ifsc_code", "ROUTING_NUMBER"), ("first_name", "PERSON"), ("pincode", "POSTAL_CODE"),
])
def test_column_name_rules(column, entity):
    assert entity in name_candidates(column)


@pytest.mark.parametrize("column", ["company", "japan_region", "panel_id", "status", "amount"])
def test_ordinary_column_names_are_not_candidates(column):
    assert name_candidates(column) == []


def test_email_address_column_is_not_also_a_postal_address():
    assert name_candidates("email_address") == ["EMAIL"]


# --- failures --------------------------------------------------------------------------


def test_missing_url_secret_fails_the_run(env):
    j = Job.model_validate({"version": 1, "name": "db", "source": {
        "kind": "sql", "url_secret": str(env["tmp"] / "missing")}})
    outcome = run(env, j)
    assert (outcome.status, outcome.summary["error"]) == ("failed", "sql_url_secret_unreadable")


def test_connect_failure_never_shows_the_url(env, caplog):
    secret = env["tmp"] / "bad.url"
    secret.write_text("postgresql+psycopg://scanner:hunter2@127.0.0.1:1/nodb")
    j = Job.model_validate({"version": 1, "name": "db", "source": {"kind": "sql", "url_secret": str(secret)}})
    outcome = run(env, j)
    assert outcome.summary["error"] in ("sql_connect_failed", "sql_driver_missing")
    assert "hunter2" not in json.dumps(outcome.summary) + caplog.text


def test_unreadable_table_is_a_failed_asset_not_zero(env, db_url):
    if not db_url.startswith("sqlite"):
        pytest.skip("SQLite view trick")
    raw = sqlite3.connect(db_url.removeprefix("sqlite:///"))
    raw.execute("CREATE TABLE gone (a TEXT)")
    raw.execute("CREATE VIEW broken AS SELECT a FROM gone")
    raw.execute("DROP TABLE gone")
    raw.commit()
    raw.close()
    j = job(env, include=["broken"])
    outcome = run(env, j)
    assert outcome.status == "partial"
    assert assets(env, j)[0]["broken"].coverage.startswith("failed:sql_")


def test_watch_is_refused_for_databases(env, tmp_path):
    path = tmp_path / "job.yaml"
    path.write_text(f"version: 1\nname: db\nwatch: true\nsource: {{kind: sql, url_secret: {env['secret']}}}\n")
    with pytest.raises(JobConfigError):
        load_job(str(path))


# --- schema drift (gap C4) -------------------------------------------------------------


def drift_job(env, url_secret, **source):
    hook = env["tmp"] / "hook.url"
    hook.write_text("http://127.0.0.1:1/hook")  # refused: events stay queued to inspect
    return Job.model_validate({
        "version": 1, "name": f"db{uuid.uuid4().hex[:6]}",
        "source": {"kind": "sql", "url_secret": url_secret, **source},
        "alerts": [{"kind": "webhook", "url_secret": str(hook)}]})


def drift_events(env, j):
    source_id = env["store"].ensure_source(j.name, "sql")
    return [e.payload for e in env["store"].claim_events(0, source_id=source_id)
            if e.kind == "schema_drift"]


def test_new_column_and_new_entity_raise_one_drift_alert(env, db_url):
    j = drift_job(env, env["secret"], include=["settings", "customers"], sample_rows=10)
    first = run(env, j)
    assert "schema_drift" not in first.summary and drift_events(env, j) == []

    engine = admin_engine(db_url)
    with engine.begin() as conn:
        add = "ADD" if is_oracle(db_url) or db_url.startswith("mssql") else "ADD COLUMN"
        conn.execute(sa.text(f"ALTER TABLE settings {add} contact VARCHAR(100)"))
        conn.execute(sa.text("UPDATE settings SET contact = 'ops@example.com'"))
    engine.dispose()
    settle(db_url)

    second = run(env, j)
    assert second.summary["schema_drift"] == {"tables_changed": 1, "new_tables": 0}
    [event] = drift_events(env, j)
    [table] = event["tables"]
    assert table["added_columns"] == ["contact"]
    assert table["new_entities_by_column"] == {"contact": ["EMAIL"]}
    assert "ops@example.com" not in json.dumps(event)


def test_dropped_column_and_new_table_are_reported(env, db_url):
    j = drift_job(env, env["secret"], include=["settings", "extra"])
    run(env, j)
    engine = admin_engine(db_url)
    with engine.begin() as conn:
        conn.execute(sa.text(f"ALTER TABLE settings DROP COLUMN {quoted(db_url, 'value')}"))
        conn.execute(sa.text("CREATE TABLE extra (note VARCHAR(20))"))
    engine.dispose()
    settle(db_url)
    second = run(env, j)
    assert second.summary["schema_drift"] == {"tables_changed": 1, "new_tables": 1}
    [event] = drift_events(env, j)
    assert event["tables"][0]["dropped_columns"] == ["value"]
    assert len(event["new_table_asset_ids"]) == 1
    engine = admin_engine(db_url)
    with engine.begin() as conn:
        conn.execute(sa.text("DROP TABLE extra"))
    engine.dispose()


def test_a_sample_that_misses_an_entity_does_not_flap(env):
    from pii_app.jobs.jobs import _schema_drift

    previous = type("Prev", (), {"asset_metadata": {
        "column_names": ["email", "phone"], "column_entities": {"email": ["EMAIL"], "phone": ["PHONE"]}}})
    now = {"column_names": ["email", "phone"], "column_entities": {"email": ["EMAIL"]}}
    assert _schema_drift(previous, now) is None


def test_metadata_only_drift_uses_column_names(env, db_url):
    j = drift_job(env, env["secret"], include=["settings"], mode="metadata_only")
    run(env, j)
    engine = admin_engine(db_url)
    with engine.begin() as conn:
        add = "ADD" if is_oracle(db_url) or db_url.startswith("mssql") else "ADD COLUMN"
        conn.execute(sa.text(f"ALTER TABLE settings {add} aadhaar_no VARCHAR(20)"))
    engine.dispose()
    settle(db_url)
    run(env, j)
    [event] = drift_events(env, j)
    assert event["tables"][0]["new_entities_by_column"] == {"aadhaar_no": ["IN_AADHAAR"]}


# --- review fixes (2026-11-16 /review of PR #2) ------------------------------------------


def test_column_named_after_a_value_is_masked_in_finding_paths(env, db_url):
    engine = admin_engine(db_url)
    with engine.begin() as conn:
        conn.execute(sa.text('CREATE TABLE odd ("ravi@example.com" VARCHAR(50))'))
        conn.execute(sa.text("INSERT INTO odd VALUES ('asha@example.com')"))
    engine.dispose()
    settle(db_url)
    try:
        j = job(env, include=["odd"])
        run(env, j)
        _, source_id = assets(env, j)
        paths = {f.structural_path for f in env["store"].findings_for_source(source_id)}
        assert paths and all("ravi@example.com" not in p for p in paths)
    finally:
        engine = admin_engine(db_url)
        with engine.begin() as conn:
            conn.execute(sa.text("DROP TABLE odd"))
        engine.dispose()


def test_table_over_the_cell_limit_is_refused_before_reading(env, monkeypatch):
    import pii_app.connectors.sql as sql_mod

    monkeypatch.setattr(sql_mod, "MAX_CELLS", 1)
    # gap T115: a table with no key to read it in parts by is still refused (the user's choice)
    j = job(env, mode="full", include=["settings"])
    outcome = run(env, j)
    assert outcome.summary["failures"] == {"sql_table_too_large": 1}


def test_sampled_table_keeps_its_tier_when_a_sample_misses(env, db_url, monkeypatch):
    import pii_app.jobs.jobs as jobs_mod

    j = job(env, include=["customers"], sample_rows=10)
    run(env, j)
    first = assets(env, j)[0]["customers"].tier
    assert first in ("RESTRICTED", "CONFIDENTIAL")
    real = jobs_mod.tier_for
    monkeypatch.setattr(jobs_mod, "tier_for", lambda labels: "UNDETERMINED")  # a sample that missed
    run(env, j)
    monkeypatch.setattr(jobs_mod, "tier_for", real)
    assert assets(env, j)[0]["customers"].tier == first


def test_findings_of_a_table_with_skipped_binary_columns_are_current(env):
    # The text columns were all read: their findings are not "unverified".
    j = job(env, mode="full", include=["customers"])
    run(env, j)
    by_locator, source_id = assets(env, j)
    customers = by_locator["customers"]
    statuses = {finding_status(f, customers, set())
                for f in env["store"].findings_for_source(source_id) if f.asset_id == customers.id}
    assert statuses == {"current"}


# --- large tables (TODOS: "Sampled SQL tables are read in full twice a run") ------------


def _statements(connector):
    seen = []
    sa.event.listen(connector.engine(), "before_cursor_execute",
                    lambda conn, cursor, statement, *rest: seen.append(statement.lower()))
    return seen


def test_large_postgres_table_is_estimated_not_counted_or_sorted(env, db_url, monkeypatch):
    import pii_app.connectors.sql as sql_mod

    if not db_url.startswith("postgresql"):
        pytest.skip("the catalogue estimate and TABLESAMPLE are PostgreSQL only")
    engine = admin_engine(db_url)
    with engine.begin() as conn:
        conn.execute(sa.text("ANALYZE customers"))  # sets the estimate (300)
    engine.dispose()
    monkeypatch.setattr(sql_mod, "EXACT_COUNT_LIMIT", 100)
    connector = SqlConnector(env["secret"], sample_rows=50)
    ref = next(r for r in connector.list_assets() if r.locator == "customers")
    seen = _statements(connector)
    documents, coverage, extra = connector.scan(ref)
    connector.close()
    assert not any("count(" in s for s in seen)
    random_reads = [s for s in seen if "random()" in s]
    assert random_reads and all("tablesample system" in s for s in random_reads)
    assert coverage == f"sampled:{extra['rows_read']}/~300"
    assert extra["rows_total_estimated"] is True and extra["rows_total"] == 300
    assert 25 <= extra["rows_read"] <= 50  # the newest half, plus what the pages held
    text = "\n".join(s.text for d in documents for s in d.segments)
    assert "user300@example.com" in text


def test_estimated_table_is_never_reported_as_wholly_read(env, db_url, monkeypatch):
    import pii_app.connectors.sql as sql_mod

    if not db_url.startswith("postgresql"):
        pytest.skip("PostgreSQL only")
    engine = admin_engine(db_url)
    with engine.begin() as conn:
        conn.execute(sa.text("ANALYZE customers"))
    engine.dispose()
    monkeypatch.setattr(sql_mod, "EXACT_COUNT_LIMIT", 100)
    connector = SqlConnector(env["secret"], sample_rows=5000)  # bigger than the table
    ref = next(r for r in connector.list_assets() if r.locator == "customers")
    _, coverage, _ = connector.scan(ref)
    connector.close()
    assert coverage.startswith("sampled:") and coverage.endswith("/~300")


def test_small_or_unestimated_tables_are_still_counted_exactly(env, db_url, monkeypatch):
    import pii_app.connectors.sql as sql_mod

    monkeypatch.setattr(sql_mod, "EXACT_COUNT_LIMIT", 100)
    if db_url.startswith(("mysql", "mariadb", "mssql")):  # always an estimate: a small one (gap T57, gap T62)
        monkeypatch.setattr(sql_mod, "EXACT_COUNT_LIMIT", 1000)
    if db_url.startswith("postgresql"):
        engine = admin_engine(db_url)
        with engine.begin() as conn:  # a fresh table: no estimate yet (reltuples -1)
            conn.execute(sa.text("DROP TABLE customers"))
        engine.dispose()
        make_db(db_url)
    connector = SqlConnector(env["secret"], sample_rows=50)
    ref = next(r for r in connector.list_assets() if r.locator == "customers")
    seen = _statements(connector)
    _, coverage, extra = connector.scan(ref)
    connector.close()
    assert any("count(" in s for s in seen)
    assert coverage == "sampled:50/300" and extra["rows_total_estimated"] is False


# --- MySQL and MariaDB (gap T57) ----------------------------------------------------------


def _mysql_only(db_url):
    if not db_url.startswith(("mysql", "mariadb")):
        pytest.skip("MySQL and MariaDB only")


# gap T57: information_schema's estimate; random rows from a RAND() filter, never count(*) or
# a sort of the whole table.
def test_large_mysql_table_is_estimated_not_counted_or_sorted(env, db_url, monkeypatch):
    import pii_app.connectors.sql as sql_mod

    _mysql_only(db_url)
    engine = admin_engine(db_url)
    with engine.begin() as conn:
        conn.execute(sa.text("ANALYZE TABLE customers"))
    engine.dispose()
    monkeypatch.setattr(sql_mod, "EXACT_COUNT_LIMIT", 100)
    connector = SqlConnector(env["secret"], sample_rows=50)
    ref = next(r for r in connector.list_assets() if r.locator == "customers")
    seen = _statements(connector)
    documents, coverage, extra = connector.scan(ref)
    connector.close()
    assert not any("count(" in s for s in seen)
    random_reads = [s for s in seen if "order by rand()" in s]
    assert random_reads and all("where rand() <" in s for s in random_reads)
    assert extra["rows_total_estimated"] is True and extra["rows_total"] > 100
    assert coverage == f"sampled:{extra['rows_read']}/~{extra['rows_total']}"
    assert 25 <= extra["rows_read"] <= 50
    assert "user300@example.com" in "\n".join(s.text for d in documents for s in d.segments)


# gap T57: read only for the whole session (a rollback keeps it), and statements time out.
def test_mysql_session_is_read_only_and_times_out(env, db_url):
    _mysql_only(db_url)
    connector = SqlConnector(env["secret"])
    with connector.engine().connect() as conn:
        conn.rollback()
        with pytest.raises(sa.exc.SQLAlchemyError):
            conn.execute(sa.text("DELETE FROM settings"))
        conn.rollback()
        if "mariadb" in conn.execute(sa.text("SELECT VERSION()")).scalar_one().lower():
            timeout = conn.execute(sa.text("SELECT @@SESSION.max_statement_time")).scalar_one()
            assert float(timeout) == 60
        else:
            timeout = conn.execute(sa.text("SELECT @@SESSION.max_execution_time")).scalar_one()
            assert int(timeout) == 60_000
    connector.close()
    engine = admin_engine(db_url)
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT COUNT(*) FROM settings")).scalar_one() == 1
    engine.dispose()


# gap T57: a URL that names no driver uses PyMySQL (MIT), never mysqlclient (GPL).
def test_a_mysql_url_without_a_driver_uses_pymysql(env, db_url):
    _mysql_only(db_url)
    plain = env["tmp"] / "plain.url"
    plain.write_text(db_url.replace("+pymysql", ""))
    connector = SqlConnector(str(plain), include=["settings"])
    assert connector.engine().driver == "pymysql"
    assert [r.locator for r in connector.list_assets()] == ["settings"]
    connector.close()


# gap T57: a column whose values are bytes though its type is not a binary one (MySQL's spatial
# types; a made-up type on SQLite) is skipped as a binary column is, never read as text.
def test_a_column_that_holds_bytes_is_skipped(env, db_url):
    if db_url.startswith(("postgresql", "oracle", "mssql")):
        pytest.skip("PostgreSQL's geometric types are read as text; Oracle and SQL Server have no POINT")
    engine = admin_engine(db_url)
    with engine.begin() as conn:
        if db_url.startswith("sqlite"):
            conn.execute(sa.text('CREATE TABLE places (id INTEGER PRIMARY KEY, email TEXT, '
                                 'spot POINT)'))
            conn.execute(sa.text("INSERT INTO places VALUES (1, 'ravi@example.com', X'0001')"))
        else:
            conn.execute(sa.text("CREATE TABLE places (id INT PRIMARY KEY, email VARCHAR(50), "
                                 "spot POINT)"))
            conn.execute(sa.text("INSERT INTO places VALUES (1, 'ravi@example.com', "
                                 "ST_GeomFromText('POINT(1 1)'))"))
        conn.execute(sa.text("CREATE TABLE spots (spot POINT)"))
        conn.execute(sa.text("INSERT INTO spots SELECT spot FROM places"))
    engine.dispose()
    try:
        connector = SqlConnector(env["secret"])
        refs = {r.locator: r for r in connector.list_assets()}
        with warnings.catch_warnings(record=True) as caught:  # "...of column 'spot'": a name
            warnings.simplefilter("always")
            documents, coverage, extra = connector.scan(refs["places"])
        assert not [w for w in caught if "spot" in str(w.message)]
        text = "\n".join(s.text for d in documents for s in d.segments)
        assert coverage == "partial:binary_columns_skipped"
        assert extra["binary_columns_skipped"] == ["spot"]
        assert "ravi@example.com" in text and "\\x" not in text and "b'" not in text
        assert connector.stats["binary_columns_skipped"] == 1
        documents, coverage, extra = connector.scan(refs["spots"])  # nothing left to read
        assert extra["binary_columns_skipped"] == ["spot"] and "\\x" not in str(documents)
        connector.close()
    finally:
        engine = admin_engine(db_url)
        with engine.begin() as conn:
            conn.execute(sa.text("DROP TABLE places"))
            conn.execute(sa.text("DROP TABLE spots"))
        engine.dispose()


def test_mysql_driver_names_pymysql_only_when_none_is_named():
    from pii_app.connectors.sql import mysql_driver

    def name(url):
        return mysql_driver(sa.engine.make_url(url)).drivername

    assert name("mysql://u:p@h/d") == "mysql+pymysql"
    assert name("mariadb://u:p@h/d") == "mariadb+pymysql"
    assert name("mysql+mysqldb://u:p@h/d") == "mysql+mysqldb"  # one named is kept
    assert name("postgresql+psycopg://u:p@h/d") == "postgresql+psycopg"
    assert name("oracle://u:p@h/?service_name=s") == "oracle+oracledb"  # gap T61
    assert name("mssql://u:p@h/d") == "mssql+pymssql"  # gap T62


# --- Oracle (gap T61) ---------------------------------------------------------------------


def _oracle_only(db_url):
    if not is_oracle(db_url):
        pytest.skip("Oracle only")


# gap T61: ALL_TABLES.NUM_ROWS, and random rows from a DBMS_RANDOM filter, never count(*) or a
# sort of the whole table.
def test_large_oracle_table_is_estimated_not_counted_or_sorted(env, db_url, monkeypatch):
    import pii_app.connectors.sql as sql_mod

    _oracle_only(db_url)
    engine = admin_engine(db_url)
    with engine.begin() as conn:
        conn.execute(sa.text("BEGIN DBMS_STATS.GATHER_TABLE_STATS(USER, 'CUSTOMERS'); END;"))
    engine.dispose()
    monkeypatch.setattr(sql_mod, "EXACT_COUNT_LIMIT", 100)
    connector = SqlConnector(env["secret"], sample_rows=50)
    ref = next(r for r in connector.list_assets() if r.locator == "customers")
    seen = _statements(connector)
    documents, coverage, extra = connector.scan(ref)
    connector.close()
    assert not any("count(" in s for s in seen)
    random_reads = [s for s in seen if "order by dbms_random.value" in s]
    assert random_reads and all("where dbms_random.value <" in s for s in random_reads)
    assert extra["rows_total_estimated"] is True and extra["rows_total"] == 300
    assert coverage == f"sampled:{extra['rows_read']}/~300"
    assert 25 <= extra["rows_read"] <= 50
    assert "user300@example.com" in "\n".join(s.text for d in documents for s in d.segments)


# gap T61: every transaction starts read-only (Oracle has no read-only session), and each round
# trip has a time limit.
def test_oracle_transactions_are_read_only_and_time_out(env, db_url):
    _oracle_only(db_url)
    connector = SqlConnector(env["secret"])
    with connector.engine().connect() as conn:
        assert conn.connection.dbapi_connection.call_timeout == 60_000
        for _ in range(2):  # a new transaction after a rollback is read-only too
            with pytest.raises(sa.exc.SQLAlchemyError):
                conn.execute(sa.text("DELETE FROM settings"))
            conn.rollback()
    connector.close()
    engine = admin_engine(db_url)
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT COUNT(*) FROM settings")).scalar_one() == 1
    engine.dispose()


# gap T61: a URL that names no driver uses python-oracledb; `protocol=tcps` is honoured (SQLAlchemy's
# own descriptor would say TCP), so against a server without TLS the connection fails.
def test_an_oracle_url_without_a_driver_uses_oracledb_and_tcps_is_kept(env, db_url):
    _oracle_only(db_url)
    plain = env["tmp"] / "plain.url"
    plain.write_text(db_url.replace("oracle+oracledb://", "oracle://"))
    connector = SqlConnector(str(plain), include=["settings"])
    assert connector.engine().driver == "oracledb"
    assert [r.locator for r in connector.list_assets()] == ["settings"]
    connector.close()
    tls = env["tmp"] / "tls.url"
    tls.write_text(db_url + "&protocol=tcps")
    with pytest.raises(SourceError) as error:
        SqlConnector(str(tls)).engine()
    assert error.value.code == "sql_connect_failed"


@pytest.mark.parametrize("url,expect", [
    ("oracle+oracledb://u:p@db.internal:1522/?service_name=ORCLPDB1&protocol=tcps",
     "(PROTOCOL=tcps)(HOST=db.internal)(PORT=1522))(CONNECT_DATA=(SERVICE_NAME=ORCLPDB1))"
     "(SECURITY=(SSL_SERVER_DN_MATCH=ON))"),
    ("oracle+oracledb://u:p@db.internal/ORCL", "(PROTOCOL=tcp)(HOST=db.internal)(PORT=1521))"
     "(CONNECT_DATA=(SID=ORCL))"),
])
def test_the_oracle_descriptor_is_built_with_its_tls(url, expect):
    pytest.importorskip("oracledb")
    from pii_app.connectors.sql import oracle_dsn

    assert expect in oracle_dsn(sa.engine.make_url(url))


@pytest.mark.parametrize("url", [
    "oracle+oracledb://u:p@tns_alias",                                  # TLS unknown
    "oracle+oracledb://u:p@h/?service_name=s&protocol=ssl",
    "oracle+oracledb://u:p@h/?service_name=s&ssl_server_dn_match=no",
    "oracle+oracledb://u:p@h/SID?service_name=s",
])
def test_an_oracle_url_whose_encryption_is_unknown_is_refused(url):
    from pii_app.connectors.sql import oracle_dsn

    with pytest.raises(SourceError) as error:
        oracle_dsn(sa.engine.make_url(url))
    assert error.value.code == "sql_url_invalid"


# --- SQL Server (gap T62) -----------------------------------------------------------------


def _mssql_only(db_url):
    if not db_url.startswith("mssql"):
        pytest.skip("SQL Server only")


# gap T62: no read-only session, so no commit: whatever ran ends rolled back.
def test_sql_server_never_commits(env, db_url):
    _mssql_only(db_url)
    connector = SqlConnector(env["secret"])
    with pytest.raises(sa.exc.SQLAlchemyError):
        with connector.engine().begin() as conn:
            conn.execute(sa.text("DELETE FROM settings"))
    connector.close()
    engine = admin_engine(db_url)
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT COUNT(*) FROM settings")).scalar_one() == 1
    engine.dispose()


# gap T62: sys.partitions' count, and random rows from a RAND(CHECKSUM(NEWID())) filter, never
# count(*) or a sort of the whole table.
def test_large_sql_server_table_is_estimated_not_counted_or_sorted(env, db_url, monkeypatch):
    import pii_app.connectors.sql as sql_mod

    _mssql_only(db_url)
    monkeypatch.setattr(sql_mod, "EXACT_COUNT_LIMIT", 100)
    connector = SqlConnector(env["secret"], sample_rows=50)
    ref = next(r for r in connector.list_assets() if r.locator == "customers")
    seen = _statements(connector)
    documents, coverage, extra = connector.scan(ref)
    connector.close()
    assert not any("count(" in s for s in seen)
    random_reads = [s for s in seen if "order by rand(checksum(newid()))" in s]
    assert random_reads and all("where rand(checksum(newid())) <" in s for s in random_reads)
    assert extra["rows_total_estimated"] is True and extra["rows_total"] == 300
    assert coverage == f"sampled:{extra['rows_read']}/~300"
    assert 25 <= extra["rows_read"] <= 50
    assert "user300@example.com" in "\n".join(s.text for d in documents for s in d.segments)


# gap T62: verify checks the certificate: against the CA it was signed by it connects, against
# the system's authorities (which do not hold that CA) it does not; require does not check.
def test_sql_server_tls_is_verified(env, db_url):
    _mssql_only(db_url)
    ca = os.getenv("PII_TEST_MSSQL_CA")
    if not ca:
        pytest.skip("PII_TEST_MSSQL_CA not set")
    base = sa.engine.make_url(db_url).difference_update_query(["encrypt", "tls_ca"])
    for query, ok in ((f"?encrypt=verify&tls_ca={ca}", True), ("?encrypt=verify", False),
                      ("?encrypt=require", True), ("", False)):
        secret = env["tmp"] / "tls.url"
        secret.write_text(base.render_as_string(hide_password=False) + query)
        connector = SqlConnector(str(secret), include=["settings"])
        if ok:
            assert [r.locator for r in connector.list_assets()] == ["settings"], query
            connector.close()
        else:
            with pytest.raises(SourceError) as error:  # verify is the default
                connector.engine()
            assert error.value.code == "sql_connect_failed", query


@pytest.mark.parametrize("url", [
    "mssql+pymssql://u:p@h/d?encrypt=maybe",
    "mssql+pymssql://u:p@h/d?encrypt=require&tls_ca=/etc/ssl/cert.pem",  # a CA only to verify
    "mssql+pymssql://u:p@/d",
])
def test_a_sql_server_url_with_unknown_tls_is_refused(url):
    pytest.importorskip("pymssql")
    from pii_app.connectors.sql import mssql_args

    with pytest.raises(SourceError) as error:
        mssql_args(sa.engine.make_url(url))
    assert error.value.code == "sql_url_invalid"


def test_the_freetds_section_takes_no_injected_lines(tmp_path):
    from pii_app.connectors.sql import tds_section

    ca = tmp_path / "ca.pem"
    ca.write_text("x")
    name = tds_section("db.internal", 1433, str(ca))
    text = open(os.environ["FREETDSCONF"]).read()
    assert f"[{name}]" in text and "check certificate hostname = yes" in text
    assert oct(os.stat(os.environ["FREETDSCONF"]).st_mode)[-3:] == "600"
    for host in ("db\n[evil]", "db];x"):
        with pytest.raises(SourceError):
            tds_section(host, 1433, str(ca))
