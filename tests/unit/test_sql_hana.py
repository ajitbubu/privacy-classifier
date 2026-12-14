"""SAP HANA through the SQL connector (gap T104), without hdbcli or a HANA server.

A fake `hana` dialect stands in for sqlalchemy-hana: SQLite underneath, named "hana", so the
connector takes its HANA paths. Its connections record every statement and the connect
arguments; `SET TRANSACTION READ ONLY` makes SQLite refuse writes until the transaction ends,
as HANA would; a TABLESAMPLE clause is recorded and then dropped (SQLite has none); and an
attached database plays SYS.M_TABLES. tests/integration/test_hana_connector.py runs against a
real HANA when PII_TEST_HANA_URL is set. Synthetic data only.
"""

import json
import random
import re
import secrets
import sqlite3
import types
import warnings

import pytest
import sqlalchemy as sa
from sqlalchemy.dialects.sqlite.pysqlite import SQLiteDialect_pysqlite

import pii_app.connectors.sql as sql_mod
from pii_app.audit.keys import load_keyring
from pii_app.connectors import budget as budget_mod
from pii_app.connectors.base import AssetReadError, SourceError
from pii_app.connectors.budget import Budget, Deferred
from pii_app.connectors.sap_contract import SAP_HANA_SQL, capabilities_of
from pii_app.connectors.sql import SqlConnector, hana_args, mysql_driver
from pii_app.jobs import saved
from pii_app.jobs.jobs import Job, RunnerConfig, SqlSource, run_job, source_budget
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

SAMPLE = re.compile(r"\s+TABLESAMPLE system\(([0-9.]+)\)", re.IGNORECASE)
FAKE = types.SimpleNamespace(path="", m_tables=None, statements=[], connect_args=[], urls=[])


class _Cursor(sqlite3.Cursor):
    def execute(self, sql, parameters=()):  # type: ignore[override]
        FAKE.statements.append(sql)
        if sql == "SET TRANSACTION READ ONLY":  # until the transaction ends
            return super().execute("PRAGMA query_only = ON")
        return super().execute(SAMPLE.sub("", sql), parameters)


class _Connection(sqlite3.Connection):
    def cursor(self, factory=_Cursor):  # type: ignore[override]
        return super().cursor(factory)

    def rollback(self):
        super().rollback()
        super().execute("PRAGMA query_only = OFF")

    def commit(self):
        super().commit()
        super().execute("PRAGMA query_only = OFF")


def _connect(*args, **kwargs):
    FAKE.connect_args.append(kwargs)
    conn = sqlite3.connect(FAKE.path, factory=_Connection)
    conn.create_function("rand", 0, random.random)
    if FAKE.m_tables:
        conn.execute("ATTACH DATABASE ? AS sys", (FAKE.m_tables,))
    return conn


_DBAPI = types.ModuleType("fake_hdbcli")
_DBAPI.__dict__.update({k: getattr(sqlite3, k) for k in dir(sqlite3) if not k.startswith("__")})
_DBAPI.connect = _connect  # type: ignore[attr-defined]


class FakeHanaDialect(SQLiteDialect_pysqlite):
    name = "hana"
    driver = "hdbcli"
    supports_statement_cache = True

    @classmethod
    def import_dbapi(cls):
        return _DBAPI

    def create_connect_args(self, url):
        FAKE.urls.append(url)
        return [], {}


@pytest.fixture
def hana(tmp_path, monkeypatch):
    """A fake HANA with customers (300 rows, a BLOB and a spatial column) and settings; the
    secret file holds its URL."""
    monkeypatch.setitem(sa.dialects.registry.impls, "hana", lambda: FakeHanaDialect)
    monkeypatch.setitem(sa.dialects.registry.impls, "hana.hdbcli", lambda: FakeHanaDialect)
    FAKE.path, FAKE.m_tables = str(tmp_path / "hana.db"), None
    FAKE.statements, FAKE.connect_args, FAKE.urls = [], [], []
    db = sqlite3.connect(FAKE.path)
    db.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, email TEXT, phone TEXT, "
               "photo BLOB, spot ST_POINT)")
    db.executemany("INSERT INTO customers VALUES (?, ?, ?, ?, ?)", [
        (i, f"user{i}@example.com", "555-123-4567", b"\x89PNG", b"\x01\x01")
        for i in range(1, 301)])
    db.execute("CREATE TABLE settings (key TEXT, value TEXT)")
    db.execute("INSERT INTO settings VALUES ('theme', 'dark')")
    db.commit()
    db.close()
    secret = tmp_path / "hana.url"
    secret.write_text("hana://scanner:pw@hana.internal:30015")
    return secret


def m_tables(tmp_path, rows):
    """SYS.M_TABLES as HANA would show it to the scanner: names in upper case, as HANA holds
    names created unquoted."""
    FAKE.m_tables = str(tmp_path / "sys.db")
    db = sqlite3.connect(FAKE.m_tables)
    db.execute("CREATE TABLE m_tables (schema_name TEXT, table_name TEXT, record_count INTEGER, "
               "is_column_table TEXT)")
    db.executemany("INSERT INTO m_tables VALUES (?, ?, ?, ?)", rows)
    db.commit()
    db.close()


def scan(secret, locator, **kwargs):
    connector = SqlConnector(str(secret), **kwargs)
    ref = next(r for r in connector.list_assets() if r.locator == locator)
    connector.probe(ref)  # the table's reflection, so what follows is the scan's own
    FAKE.statements.clear()
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # no warning names a column
        result = connector.scan(ref)
    connector.close()
    return result


# --- TLS and limits (gap T104) ---------------------------------------------------------------

@pytest.mark.parametrize("query, encrypt, validate", [
    ("", "true", "true"),                                             # the default: verified
    ("?encrypt=true&sslValidateCertificate=false", "true", "false"),  # encrypted, not checked
    ("?ENCRYPT=False", "false", "false"),                             # any case, as hdbcli reads
    ("?encrypt=false&sslvalidatecertificate=false", "false", "false"),
])
def test_hana_tls_is_verified_unless_the_url_says_otherwise(query, encrypt, validate):
    url, args = hana_args(sa.engine.make_url(f"hana://u:p@h.internal:30015{query}"))
    assert args == {"encrypt": encrypt, "sslValidateCertificate": validate,
                    "connectTimeout": "15000", "communicationTimeout": "60000"}
    assert dict(url.query) == {}  # never passed twice, in another case


def test_hana_options_the_connector_does_not_set_are_kept():
    url, _ = hana_args(sa.engine.make_url(
        "hana://u:p@h.internal:443?sslTrustStore=/etc/ca.pem&connectTimeout=1"))
    assert dict(url.query) == {"sslTrustStore": "/etc/ca.pem"}  # the time limits are ours


@pytest.mark.parametrize("url", [
    "hana://u:p@h:30015?encrypt=maybe",
    "hana://u:p@h:30015?sslValidateCertificate=yes",
    "hana://u:p@h:30015?encrypt=false&sslValidateCertificate=true",  # checked but plaintext
    "hana://u:p@h:30015?encrypt=true&ENCRYPT=false",                 # named twice
    "hana://u:p@h:30015?encrypt=true&encrypt=false",
    "hana://u:p@:30015",
])
def test_a_hana_url_whose_encryption_is_unclear_is_refused(url):
    with pytest.raises(SourceError) as error:
        hana_args(sa.engine.make_url(url))
    assert error.value.code == "sql_url_invalid"


def test_a_hana_url_keeps_its_driver():
    assert mysql_driver(sa.engine.make_url("hana://u:p@h:30015")).drivername == "hana"


# --- the connection (gap T104) -----------------------------------------------------------------

def test_the_connector_passes_its_tls_and_limits_to_hdbcli(hana):
    hana.write_text("hana://scanner:pw@hana.internal:30015?Encrypt=TRUE&sslTrustStore=/ca.pem")
    connector = SqlConnector(str(hana))
    connector.engine()
    assert capabilities_of(connector) is SAP_HANA_SQL
    connector.close()
    assert FAKE.connect_args[0] == {"encrypt": "true", "sslValidateCertificate": "true",
                                    "connectTimeout": "15000", "communicationTimeout": "60000"}
    assert dict(FAKE.urls[0].query) == {"sslTrustStore": "/ca.pem"}


def test_every_hana_transaction_is_read_only(hana):
    connector = SqlConnector(str(hana))
    with connector.engine().connect() as conn:
        for _ in range(2):  # a new transaction after a rollback is read-only too
            FAKE.statements.clear()
            with pytest.raises(sa.exc.SQLAlchemyError):
                conn.execute(sa.text("DELETE FROM settings"))
            assert FAKE.statements[0] == "SET TRANSACTION READ ONLY"
            conn.rollback()
    connector.close()
    db = sqlite3.connect(FAKE.path)
    assert db.execute("SELECT COUNT(*) FROM settings").fetchone() == (1,)
    db.close()


def test_hana_primary_key_identity_survives_bounded_parts(hana, monkeypatch):
    from pii_app.schema import RecordIdentity

    connector = SqlConnector(str(hana), mode="full")
    ref = next(ref for ref in connector.list_assets() if ref.locator.endswith("customers"))
    connector.probe(ref)
    monkeypatch.setattr(sql_mod, "MAX_CELLS", 10)
    monkeypatch.setattr(sql_mod, "PART_CELLS", 4)
    seen = []

    def fingerprint(values):
        seen.append(values)
        return RecordIdentity(key_id="test-key", digest=f"opaque-{len(seen):x}")

    parts, _, _ = connector.scan(ref, record_fingerprinter=fingerprint)
    batches = list(parts)
    assert parts.coverage() == "partial:binary_columns_skipped"
    assert parts.metadata()["consistency"] == "best_effort"
    identities = [segment.record_identity for part in batches for document in part.documents
                  for segment in document.segments if segment.record_identity is not None]
    assert len(identities) == 300 and len(seen) == 300
    assert seen[0] == [("id", 1)] and seen[-1] == [("id", 300)]
    assert "300" not in repr(identities)
    assert all(part.extra["records_without_identity"] == 0 for part in batches)
    connector.close()


@pytest.mark.parametrize("row_count_changed", [False, True])
def test_a_large_hana_table_resumes_from_its_encrypted_keyset_checkpoint(
        hana, tmp_path, monkeypatch, row_count_changed):
    monkeypatch.setattr(sql_mod, "MAX_CELLS", 50)
    job = Job.model_validate({"version": 1, "name": "hana-resume", "source": {
        "kind": "sql", "url_secret": str(hana), "mode": "full", "sample_rows": 5}})
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    ledger = tmp_path / "ledger.key"
    ledger.write_bytes(secrets.token_bytes(32))
    ledger.chmod(0o600)
    keyring = load_keyring(str(ring))
    store_url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(store_url)
    store = Store(store_url)
    config = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)
    settings = Settings(provider="none", ocr=False, ledger_key_file=str(ledger))
    run = lambda: run_job(job, store=store, pipeline=Pipeline(), keyring=keyring,  # noqa: E731
                          settings=settings, config=config)
    original = sql_mod.TableParts.__iter__
    interrupted = False

    def fail_after_first_part(parts):
        nonlocal interrupted
        for index, part in enumerate(original(parts)):
            yield part
            if parts.table.name == "customers" and index == 0 and not interrupted:
                interrupted = True
                raise AssetReadError("sql_read_failed")

    monkeypatch.setattr(sql_mod.TableParts, "__iter__", fail_after_first_part)
    try:
        first = run()
        assert first.status == "partial"
        source_id = store.ensure_source(job.name, "sql")
        asset = next(a for a in store.assets_for_source(source_id)
                     if a.locator.lower().endswith("customers"))
        assert isinstance(asset.asset_metadata.get("sql_checkpoint"), str)
        assert asset.coverage.startswith("failed:")

        if row_count_changed:
            db = sqlite3.connect(FAKE.path)
            db.execute("INSERT INTO customers VALUES (301, 'new@example.com', '555-123-4567', ?, ?)",
                       (b"\\x89PNG", b"\\x01\\x01"))
            db.commit()
            db.close()

        FAKE.statements.clear()
        second = run()
        assert second.status == "completed", second.summary
        keyset_queries = [statement for statement in FAKE.statements
                          if "FROM customers" in statement and "ORDER BY customers.id" in statement]
        assert keyset_queries
        if row_count_changed:
            assert "customers.id >" not in keyset_queries[0]  # changed row count restarts safely
        else:
            assert "customers.id >" in keyset_queries[0]  # same count resumes after the committed key
        asset = next(a for a in store.assets_for_source(source_id)
                     if a.locator.lower().endswith("customers"))
        assert asset.coverage == "partial:binary_columns_skipped"
        assert "sql_checkpoint" not in asset.asset_metadata
        assert asset.asset_metadata["sap_scan_plan"]["product"] == "sap_hana_sql"
        assert asset.asset_metadata["sap_scan_plan"]["consistent_snapshot"] is False
        asset_findings = [finding for finding in store.findings_for_source(source_id)
                          if finding.asset_id == asset.id]
        assert asset_findings
        assert all(finding.record_identity_key_id and finding.record_identity_digest
                   for finding in asset_findings)
        assert len({finding.record_identity_digest for finding in asset_findings}) == \
            300 + int(row_count_changed)
        assert all(finding.last_seen_run_id == asset.last_scanned_run_id
                   for finding in asset_findings)
    finally:
        store.close()


def test_without_the_driver_a_hana_source_fails_with_a_fixed_code(tmp_path):
    try:
        import sqlalchemy_hana  # noqa: F401
    except ImportError:
        pass
    else:
        pytest.skip("sqlalchemy-hana is installed")
    secret = tmp_path / "hana.url"
    secret.write_text("hana://scanner:pw@hana.internal:30015")
    with pytest.raises(SourceError) as error:
        SqlConnector(str(secret)).engine()
    assert error.value.code == "sql_driver_missing" and "pw" not in str(error.value)


# --- reading (gap T104) --------------------------------------------------------------------------

def test_a_large_column_table_is_estimated_and_sampled_by_pages(hana, tmp_path, monkeypatch):
    m_tables(tmp_path, [("MAIN", "CUSTOMERS", 200, "TRUE"), ("MAIN", "CUSTOMERS", 100, "TRUE")])
    monkeypatch.setattr(sql_mod, "EXACT_COUNT_LIMIT", 100)
    documents, coverage, extra = scan(hana, "customers", sample_rows=50)
    seen = [s.lower() for s in FAKE.statements]
    assert any("from sys.m_tables" in s for s in seen)
    assert not any("count(" in s for s in seen)
    random_reads = [s for s in seen if "order by rand()" in s]
    # 50 x 3 of ~300 rows: 50 %, written into the SQL, never a parameter
    assert random_reads and all("tablesample system(50.000000)" in s for s in random_reads)
    assert extra["rows_total_estimated"] is True and extra["rows_total"] == 300
    assert coverage == f"sampled:{extra['rows_read']}/~300"
    assert 25 <= extra["rows_read"] <= 50
    assert "user300@example.com" in "\n".join(s.text for d in documents for s in d.segments)


def test_a_large_row_table_is_sampled_with_a_rand_filter(hana, tmp_path, monkeypatch):
    # TABLESAMPLE reads column tables only: a partition in the row store means none
    m_tables(tmp_path, [("MAIN", "CUSTOMERS", 200, "TRUE"), ("MAIN", "CUSTOMERS", 100, "FALSE")])
    monkeypatch.setattr(sql_mod, "EXACT_COUNT_LIMIT", 100)
    _, coverage, extra = scan(hana, "customers", sample_rows=50)
    seen = [s.lower() for s in FAKE.statements]
    assert not any("tablesample" in s or "count(" in s for s in seen)
    random_reads = [s for s in seen if "order by rand()" in s]
    assert random_reads and all("where rand() <" in s for s in random_reads)
    assert coverage == f"sampled:{extra['rows_read']}/~300"


@pytest.mark.parametrize("rows", [None, []])  # M_TABLES not readable; or no row for the table
def test_without_an_estimate_a_hana_table_is_counted(hana, tmp_path, monkeypatch, rows):
    if rows is not None:
        m_tables(tmp_path, rows)
    monkeypatch.setattr(sql_mod, "EXACT_COUNT_LIMIT", 100)
    _, coverage, extra = scan(hana, "customers", sample_rows=50)
    seen = [s.lower() for s in FAKE.statements]
    assert any("count(" in s for s in seen) and not any("tablesample" in s for s in seen)
    assert coverage == "sampled:50/300" and extra["rows_total_estimated"] is False


def test_hana_binary_and_spatial_columns_are_skipped(hana):
    documents, coverage, extra = scan(hana, "customers", mode="full")
    text = "\n".join(s.text for d in documents for s in d.segments)
    assert coverage == "partial:binary_columns_skipped"
    assert extra["binary_columns_skipped"] == ["photo", "spot"]  # BLOB; ST_POINT's bytes
    assert "user1@example.com" in text and "PNG" not in text and "b'" not in text


def test_hana_metadata_only_reads_no_value(hana):
    documents, coverage, extra = scan(hana, "customers", mode="metadata_only")
    assert documents == [] and coverage == "metadata_only"
    assert {"column": "email", "entity": "EMAIL"} in extra["name_based_candidates"]
    assert not any("from customers" in s.lower() for s in FAKE.statements)


def test_hana_sql_queries_use_the_shared_provider_request_budget(hana, monkeypatch):
    calls = []

    def take_turn(host, _sleep, tries=None, on_wait=None):
        calls.append(host)
        if on_wait is not None:
            on_wait(0.25)

    monkeypatch.setattr(budget_mod, "wait_turn", take_turn)
    connector = SqlConnector(str(hana))
    engine = connector.engine()
    with budget_mod.using(Budget(object(), "sap:hana:hana.internal:30015", per_minute=30)):
        with engine.connect() as connection:
            assert connection.execute(sa.text("SELECT 1")).scalar_one() == 1
    connector.close()
    assert calls == ["hana.internal:30015"]
    assert connector.stats["provider_budget_wait_ms"] == 250


# sap R8: the request budget counts the queries a read sends, never the SET TRANSACTION READ
# ONLY each transaction starts with (sent on the raw DBAPI cursor, outside the hook).
def test_hana_budget_does_not_count_set_transaction(hana, monkeypatch):
    turns = []
    monkeypatch.setattr(budget_mod, "wait_turn",
                        lambda host, _sleep, tries=None, on_wait=None: turns.append(
                            FAKE.statements[-1] if FAKE.statements else None))
    connector = SqlConnector(str(hana))
    engine = connector.engine()
    FAKE.statements.clear()
    with budget_mod.using(Budget(object(), "sql", per_minute=30)):
        with engine.connect() as connection:
            connection.execute(sa.text("SELECT 1"))
            connection.execute(sa.text("SELECT 2"))
    connector.close()
    assert FAKE.statements == ["SET TRANSACTION READ ONLY", "SELECT 1", "SELECT 2"]
    assert len(turns) == 2  # one turn per query, none for SET TRANSACTION


def test_hana_sql_budget_deferral_stops_the_query_with_a_fixed_code(hana, monkeypatch):
    def defer(_host, _sleep, tries=None, on_wait=None):
        raise Deferred(1234)

    monkeypatch.setattr(budget_mod, "wait_turn", defer)
    connector = SqlConnector(str(hana))
    engine = connector.engine()
    with budget_mod.using(Budget(object(), "sap:hana:hana.internal:30015", per_minute=1)):
        with engine.connect() as connection, pytest.raises(AssetReadError, match="throttled"):
            connection.execute(sa.text("SELECT 1"))
    assert connector.stats["provider_budget_deferrals"] == 1
    connector.close()


def test_hana_connection_limit_is_shared_and_released_on_disconnect(hana, tmp_path, monkeypatch):
    store_url = f"sqlite:///{tmp_path / 'budget.db'}"
    store_mod.migrate(store_url)
    shared_store = Store(store_url)
    monkeypatch.setattr(budget_mod, "MAX_SLOT_WAIT_SECONDS", 0)
    first_connector, second_connector = SqlConnector(str(hana)), SqlConnector(str(hana))
    first_engine, second_engine = first_connector.engine(), second_connector.engine()
    first_budget = Budget(shared_store, "sap:hana:hana.internal:30015", max_concurrent=1)
    second_budget = Budget(shared_store, "sap:hana:hana.internal:30015", max_concurrent=1)
    try:
        with budget_mod.using(first_budget):
            with first_engine.connect() as first:
                assert first.execute(sa.text("SELECT 1")).scalar_one() == 1
                with shared_store._read() as conn:
                    assert conn.execute(sa.select(sa.func.count()).select_from(
                        store_mod.provider_slots)).scalar_one() == 1
                with budget_mod.using(second_budget):
                    with second_engine.connect() as second:
                        with pytest.raises(AssetReadError, match="throttled"):
                            second.execute(sa.text("SELECT 1"))
        with shared_store._read() as conn:
            assert conn.execute(sa.select(sa.func.count()).select_from(
                store_mod.provider_slots)).scalar_one() == 0
        with budget_mod.using(second_budget), second_engine.connect() as second:
            assert second.execute(sa.text("SELECT 1")).scalar_one() == 1
    finally:
        first_connector.close()
        second_connector.close()
        shared_store.close()


# --- the saved form (gap T104) -------------------------------------------------------------------

SQL = {"engine": "hana", "host": "hana.internal", "port": None, "database": "SAPHANADB",
       "username": "scanner"}
PASSWORD = "pw-Not-Real/with:odd@chars"


@pytest.mark.parametrize("tls, encrypt, validate", [
    ("verify", "true", "true"), ("require", "true", "false"), ("off", "false", "false")])
def test_the_hana_url_is_built_on_the_server(tls, encrypt, validate):
    form, creds = saved.parse("sql", {**SQL, "tls": tls}, {"password": PASSWORD})
    url = sa.engine.make_url(saved.sql_url(form, creds["password"]))
    assert url.drivername == "hana" and url.password == PASSWORD and url.host == "hana.internal"
    assert url.port == 30015 and url.database is None  # the database field is a schema
    assert dict(url.query) == {"encrypt": encrypt, "sslValidateCertificate": validate}
    _, args = hana_args(url)  # and the connector reads it back the same
    assert (args["encrypt"], args["sslValidateCertificate"]) == (encrypt, validate)


def test_hana_cloud_is_reached_on_the_port_given():
    form, _ = saved.parse("sql", {**SQL, "port": 443}, {"password": PASSWORD})
    assert sa.engine.make_url(saved.sql_url(form, PASSWORD)).port == 443


@pytest.mark.parametrize("schemas, expect", [
    (None, ["SAPHANADB"]), (["HR", "PAYROLL"], ["HR", "PAYROLL"])])
def test_the_hana_job_reads_the_schema_named(schemas, expect):
    form, creds = saved.parse("sql", {**SQL, "schemas": schemas}, {"password": PASSWORD})
    source, secret = saved._source("sql", form, creds)
    assert source["schemas"] == expect
    SqlSource.model_validate({**source, "url_secret": "/run/secrets/hana.url"})  # a valid job
    assert sa.engine.make_url(secret["url_secret"]).password == PASSWORD
    assert PASSWORD not in str(source)


def test_saved_hana_source_exposes_shared_rate_and_connection_budgets():
    form, credentials = saved.parse("sql", {
        **SQL, "max_concurrent_requests": 2, "requests_per_minute": 60,
    }, {"password": PASSWORD})
    with saved._Prepared("hana-budget", "sql", form, credentials, None) as job:
        assert job.requests_per_minute == 60
        assert isinstance(job.source, SqlSource)
        assert job.source.max_concurrent_requests == 2
        configured = source_budget(job, object())
        assert configured.scope == "sql"  # sap R8: keyed by the host the connector reads
        assert configured.max_concurrent == 2


def test_other_engines_keep_the_default_schema():
    form, creds = saved.parse("sql", {**SQL, "engine": "postgresql"}, {"password": PASSWORD})
    assert saved._source("sql", form, creds)[0]["schemas"] is None
