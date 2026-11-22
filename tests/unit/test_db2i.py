"""DB2 for i connector (gap T53) against a JDBC-shaped fake: SQLite with each IBM i library an
attached database, behind the java.sql calls the connector makes (DatabaseMetaData, prepared
statements, result sets). There is no IBM i system and no Java runtime here: the SQL the
connector writes runs on SQLite after two rewrites (RAND, FETCH FIRST). Invented values only."""

import json
import re
import secrets
import sqlite3
import sys
import types
import uuid

import pytest

from pii_app.audit.keys import load_keyring
from pii_app.connectors import db2i
from pii_app.connectors.base import AssetReadError, SourceError
from pii_app.connectors.db2i import Db2iConnector, jdbc_connect, properties, quote
from pii_app.jobs.jobs import Job, JobConfigError, RunnerConfig, build_connector, run_job
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

HOST, USER, PASSWORD = "ibmi.example.internal", "SCANUSR", "pw-" + secrets.token_hex(8)
ODD = 'NOTE"S; DROP'  # a table name with a quote in it
TYPES = {"INTEGER": 4, "VARCHAR": 12, "BLOB": 2004, "VARBINARY": -3, "TIMESTAMP": 93}


class Result:
    """A java.sql.ResultSet: metadata rows are dicts (by column label), query rows tuples
    (1-based index)."""

    def __init__(self, rows):
        self.rows, self.at, self.closed = rows, -1, False

    def next(self):
        self.at += 1
        return self.at < len(self.rows)

    def getString(self, key):
        row = self.rows[self.at]
        value = row[key] if isinstance(key, str) else row[key - 1]
        return None if value is None else str(value)

    def getInt(self, key):
        return int(self.rows[self.at][key])

    def close(self):
        self.closed = True


def _like(pattern: str, name: str) -> bool:
    regex = "".join(".*" if c == "%" else "." if c == "_" else re.escape(c) for c in pattern)
    return re.fullmatch(regex, name) is not None


class Meta:
    def __init__(self, db):
        self.db = db

    def _libraries(self, pattern):
        return [row[1] for row in self.db.execute("PRAGMA database_list")
                if row[1] not in ("main", "temp") and _like(pattern, row[1])]

    def getTables(self, catalog, schema_pattern, table_pattern, kinds):
        assert catalog is None and kinds is None
        rows = []
        for library in self._libraries(schema_pattern):
            for name, kind in self.db.execute(
                    f'SELECT name, type FROM {quote(library)}.sqlite_master '
                    "WHERE type IN ('table', 'view')"):
                if _like(table_pattern, name):
                    rows.append({"TABLE_SCHEM": library, "TABLE_NAME": name,
                                 "TABLE_TYPE": kind.upper()})
        return Result(rows)

    def _info(self, schema_pattern, table_pattern):
        for library in self._libraries(schema_pattern):
            for (name,) in self.db.execute(f"SELECT name FROM {quote(library)}.sqlite_master "
                                           "WHERE type IN ('table', 'view')"):
                if _like(table_pattern, name):
                    yield library, name, self.db.execute(
                        f"PRAGMA {quote(library)}.table_info({quote(name)})").fetchall()

    def getColumns(self, catalog, schema_pattern, table_pattern, column_pattern):
        return Result([{"TABLE_SCHEM": library, "TABLE_NAME": name, "ORDINAL_POSITION": cid + 1,
                        "COLUMN_NAME": column, "TYPE_NAME": kind, "DATA_TYPE": TYPES[kind.upper()]}
                       for library, name, info in self._info(schema_pattern, table_pattern)
                       for cid, column, kind, *_ in info])

    def getPrimaryKeys(self, catalog, schema, table):
        return Result([{"TABLE_SCHEM": library, "TABLE_NAME": name, "KEY_SEQ": pk,
                        "COLUMN_NAME": column}
                       for library, name, info in self._info(schema, table)
                       for _, column, _, _, _, pk in info if pk])


class Statement:
    def __init__(self, conn, sql):
        self.conn, self.sql, self.timeout, self.closed = conn, sql, None, False

    def setQueryTimeout(self, seconds):
        self.timeout = seconds

    def executeQuery(self):
        sql = self.sql.replace("ORDER BY RAND()", "ORDER BY random()")
        sql = re.sub(r"FETCH FIRST (\d+) ROWS ONLY", r"LIMIT \1", sql)
        if self.conn.fail_queries:
            raise RuntimeError(f"SQL0204 {HOST} {USER} {PASSWORD} user7@example.com")
        return Result(self.conn.db.execute(sql).fetchall())

    def close(self):
        self.closed = True


class Connection:
    """A java.sql.Connection over SQLite."""

    def __init__(self, db):
        self.db, self.statements, self.closed = db, [], False
        self.fail_queries = self.fail_catalog = False

    def getMetaData(self):
        if self.fail_catalog:
            raise RuntimeError(f"connection to {HOST} lost")
        return Meta(self.db)

    def prepareStatement(self, sql):
        statement = Statement(self, sql)
        self.statements.append(statement)
        return statement

    def close(self):
        self.closed = True


@pytest.fixture
def system(tmp_path):
    db = sqlite3.connect(":memory:")
    for library in ("CUST_LIB", "CUSTXLIB", "HR"):  # CUSTXLIB matches the pattern CUST_LIB
        db.execute(f"ATTACH DATABASE ':memory:' AS {quote(library)}")
    db.execute('CREATE TABLE "CUST_LIB"."CUSTOMERS" ("ID" INTEGER PRIMARY KEY, "EMAIL" VARCHAR, '
               '"PHONE" VARCHAR, "PHOTO" BLOB, "TOKEN" VARBINARY, "CREATED" TIMESTAMP)')
    db.executemany('INSERT INTO "CUST_LIB"."CUSTOMERS" VALUES (?, ?, ?, ?, ?, ?)', [
        (i, f"user{i}@example.com", "555-123-4567", b"\x89PNG", b"\x00\x01",
         "2020-01-01 10:00:00.000000") for i in range(1, 301)])
    db.execute('CREATE TABLE "CUST_LIB"."SETTINGS" ("KEY" VARCHAR, "VALUE" VARCHAR)')
    db.execute("INSERT INTO \"CUST_LIB\".\"SETTINGS\" VALUES ('theme', 'dark')")
    db.execute(f'CREATE TABLE "CUST_LIB".{quote(ODD)} ("TEXT" VARCHAR)')
    db.execute(f"INSERT INTO \"CUST_LIB\".{quote(ODD)} VALUES ('call 555-123-4567')")
    db.execute('CREATE VIEW "CUST_LIB"."RECENT" AS SELECT "ID", "EMAIL" FROM "CUSTOMERS" '
               'WHERE "ID" > 290')
    db.execute('CREATE TABLE "CUSTXLIB"."DECOY" ("EMAIL" VARCHAR)')
    db.execute('CREATE TABLE "HR"."KYC" ("AADHAAR_NO" VARCHAR, "CUST_EMAIL" VARCHAR)')
    db.commit()
    secret = tmp_path / "db2i.pw"
    secret.write_text(PASSWORD + "\n")
    conn = Connection(db)
    calls = []

    def connect(jar, host, props):
        calls.append((jar, host, props))
        return conn

    yield {"conn": conn, "calls": calls, "connect": connect, "secret": str(secret), "tmp": tmp_path}
    db.close()


def connector(system, **options) -> Db2iConnector:
    options.setdefault("libraries", ["CUST_LIB"])
    return Db2iConnector(HOST, USER, system["secret"], connect=system["connect"], **options)


def ref_of(made, locator):
    return next(r for r in made.list_assets() if r.locator == locator)


def text_of(documents) -> str:
    return "\n".join(s.text for d in documents for s in d.segments)


# gap T53: listing
def test_tables_and_views_of_the_named_libraries_only(system):
    made = connector(system)
    refs = list(made.list_assets())
    assert [r.locator for r in refs] == [f"CUST_LIB.{n}" for n in
                                         sorted(["CUSTOMERS", "SETTINGS", ODD, "RECENT"])]
    assert refs[0].metadata == {"kind": "table", "schema": "CUST_LIB"}  # not CUSTXLIB's DECOY
    assert refs[0].filename.endswith(".sqltable") and refs[0].digest == "db2i:sampled"
    assert made.resample is True and made.kind == "db2i"
    chosen = connector(system, libraries=["CUST_LIB", "HR"], include=["*.CUSTOMERS", "HR.*"],
                       exclude=["*.KYC"])
    assert [r.locator for r in chosen.list_assets()] == ["CUST_LIB.CUSTOMERS"]


# gap T53: the connection: read-only, TLS unless turned off, the password from its file
def test_connection_properties(system):
    connector(system).jdbc()
    jar, host, props = system["calls"][0]
    assert jar == db2i.DEFAULT_JAR and host == HOST
    assert props == {"user": USER, "password": PASSWORD, "secure": "true",
                     "access": "read only", "naming": "sql", "date format": "iso",
                     "prompt": "false"}
    assert properties(USER, PASSWORD, tls=False)["secure"] == "false"
    made = connector(system, tls=False, driver_jar="/srv/jt400.jar")
    made.jdbc()
    assert system["calls"][1][0] == "/srv/jt400.jar"
    assert system["calls"][1][2]["secure"] == "false"
    assert PASSWORD not in repr(made) and HOST not in repr(made)
    made.close()
    assert system["conn"].closed


# gap T53 (gap O2): newest rows by primary key plus random rows, every statement timed out
def test_a_large_table_is_sampled_with_the_newest_rows(system):
    made = connector(system, sample_rows=20)
    documents, coverage, extra = made.scan(ref_of(made, "CUST_LIB.CUSTOMERS"))
    assert coverage == "sampled:20/300" and extra["rows_read"] == 20
    text = text_of(documents)
    for newest in range(291, 301):  # the first half of the sample: the highest keys
        assert f"user{newest}@example.com" in text
    assert "\\x89PNG" not in text and "PNG" not in text
    sql = [s.sql for s in system["conn"].statements]
    assert any('ORDER BY "ID" DESC FETCH FIRST 10 ROWS ONLY' in q for q in sql)
    assert any("ORDER BY RAND() FETCH FIRST 20 ROWS ONLY" in q for q in sql)
    assert all(s.timeout == 60 and s.closed for s in system["conn"].statements)
    assert extra["column_profile"]["EMAIL"] == {"type": "VARCHAR", "non_null": 20,
                                                "name_entities": ["EMAIL"]}


# gap T53: binary columns (BLOB, FOR BIT DATA) are skipped and listed
def test_binary_columns_are_skipped_and_listed(system):
    made = connector(system, mode="full")
    documents, coverage, extra = made.scan(ref_of(made, "CUST_LIB.CUSTOMERS"))
    assert coverage == "partial:binary_columns_skipped"
    assert extra["binary_columns_skipped"] == ["PHOTO", "TOKEN"]
    assert extra["rows_read"] == 300 and extra["columns"] == 6
    assert made.stats["binary_columns_skipped"] == 2


def test_small_tables_and_views_are_read_whole(system):
    made = connector(system)
    documents, coverage, extra = made.scan(ref_of(made, "CUST_LIB.SETTINGS"))
    assert coverage == "full" and "dark" in text_of(documents)
    documents, coverage, _ = made.scan(ref_of(made, "CUST_LIB.RECENT"))
    assert coverage == "full" and "user300@example.com" in text_of(documents)


# gap T53: names are quoted, so a quote in one is part of the name, not SQL
def test_an_odd_table_name_is_quoted(system):
    made = connector(system)
    documents, coverage, _ = made.scan(ref_of(made, f"CUST_LIB.{ODD}"))
    assert coverage == "full" and "555-123-4567" in text_of(documents)
    assert any('"NOTE""S; DROP"' in s.sql for s in system["conn"].statements)
    made.probe(ref_of(made, f"CUST_LIB.{ODD}"))


# gap T53 (gap A9): column names only, no value read
def test_metadata_only_reads_names_not_values(system):
    made = connector(system, mode="metadata_only", libraries=["HR"])
    documents, coverage, extra = made.scan(ref_of(made, "HR.KYC"))
    assert documents == [] and coverage == "metadata_only"
    assert {c["entity"] for c in extra["name_based_candidates"]} == {"IN_AADHAAR", "EMAIL"}
    assert system["conn"].statements == []


# gap T53: failures are fixed codes, never the host, the user, the password or a value
def test_failures_are_fixed_codes(system, tmp_path):
    missing = Db2iConnector(HOST, USER, str(tmp_path / "nothing"), ["CUST_LIB"],
                            connect=system["connect"])
    with pytest.raises(SourceError, match="^db2i_password_secret_unreadable$"):
        list(missing.list_assets())

    made = connector(system)
    ref = ref_of(made, "CUST_LIB.CUSTOMERS")
    system["conn"].fail_queries = True
    for call in (lambda: made.scan(ref), lambda: made.probe(ref)):
        with pytest.raises(AssetReadError) as raised:
            call()
        assert raised.value.code == "sql_read_failed"
        assert raised.value.__cause__ is None and raised.value.__context__ is not None
        assert all(s not in str(raised.value) for s in (HOST, USER, PASSWORD, "user7"))
    system["conn"].fail_queries = False
    system["conn"].fail_catalog = True
    with pytest.raises(SourceError, match="^sql_catalog_unreadable$"):
        list(connector(system).list_assets())
    with pytest.raises(AssetReadError, match="^sql_table_unreadable$"):
        made.scan(ref)
    system["conn"].fail_catalog = False
    gone = db2i.AssetRef(locator="CUST_LIB.GONE", filename="GONE.sqltable", digest="db2i:sampled",
                         metadata={"kind": "table", "schema": "CUST_LIB"})
    with pytest.raises(AssetReadError, match="^sql_table_unreadable$"):
        made.scan(gone)
    with pytest.raises(AssetReadError, match="^sql_tables_are_read_as_rows$"):
        made.read(ref)
    with pytest.raises(SourceError, match="^watch_not_supported$"):
        made.refs_for(["CUST_LIB.CUSTOMERS"])


# gap T53: JTOpen through JPype, with a fake jpype module
class FakeJpype(types.ModuleType):
    def __init__(self, started=False, start_fails=False, driver_missing=False,
                 connect_fails=False):
        super().__init__("jpype")
        self.started, self.start_fails = started, start_fails
        self.driver_missing, self.connect_fails = driver_missing, connect_fails
        self.classpath, self.url, self.props = None, None, {}

    def isJVMStarted(self):
        return self.started

    def startJVM(self, classpath, convertStrings):
        if self.start_fails:
            raise OSError("JVM DLL not found: /usr/lib/jvm")
        assert convertStrings is True
        self.started, self.classpath = True, classpath

    def JClass(self, name):
        fake = self
        if name == db2i.DRIVER_CLASS:
            if self.driver_missing:
                raise TypeError(f"Class {name} is not found")
            return object
        if name == "java.util.Properties":
            class Properties:
                def setProperty(self, key, value):
                    fake.props[key] = value
            return Properties
        assert name == "java.sql.DriverManager"

        class DriverManager:
            @staticmethod
            def getConnection(url, props):
                if fake.connect_fails:
                    raise RuntimeError(f"cannot reach {HOST} as {USER}")
                fake.url = url
                return "a connection"
        return DriverManager


def test_jdbc_connect(tmp_path, monkeypatch):
    jar = tmp_path / "jt400.jar"
    props = properties(USER, PASSWORD, tls=True)
    monkeypatch.setitem(sys.modules, "jpype", None)  # the ibmi extra is not installed
    with pytest.raises(SourceError, match="^db2i_driver_missing$"):
        jdbc_connect(str(jar), HOST, props)
    fake = FakeJpype()
    monkeypatch.setitem(sys.modules, "jpype", fake)
    with pytest.raises(SourceError, match="^db2i_driver_missing$"):  # no jar
        jdbc_connect(str(jar), HOST, props)
    jar.write_bytes(b"PK")
    assert jdbc_connect(str(jar), HOST, props) == "a connection"
    assert fake.classpath == [str(jar)] and fake.url == f"jdbc:as400://{HOST}"
    assert fake.props == props
    for broken, code in ((FakeJpype(start_fails=True), "java_runtime_missing"),
                         (FakeJpype(started=True, driver_missing=True), "db2i_driver_missing"),
                         (FakeJpype(connect_fails=True), "db2i_connect_failed")):
        monkeypatch.setitem(sys.modules, "jpype", broken)
        with pytest.raises(SourceError) as raised:
            jdbc_connect(str(jar), HOST, props)
        assert raised.value.code == code and raised.value.__cause__ is None
        assert HOST not in str(raised.value) and USER not in str(raised.value)


# gap T53: the job file and a whole run (findings, the column classifier, schema drift)
def _job(system, **source):
    return Job.model_validate({"version": 1, "name": f"ibmi{uuid.uuid4().hex[:6]}",
                               "source": {"kind": "db2i", "host": HOST, "user": USER,
                                          "password_secret": system["secret"],
                                          "libraries": ["CUST_LIB"], **source}})


@pytest.mark.parametrize("field, value", [
    ("host", "ibmi;secure=false"), ("host", "ibmi/LIB"), ("host", ""),
    ("libraries", ["cust_lib"]), ("libraries", []), ("libraries", ['A"B']),
    ("mode", "everything"), ("sample_rows", 0),
])
def test_bad_job_fields_are_refused(system, field, value):
    with pytest.raises(ValueError):
        _job(system, **{field: value})


def test_a_db2i_job_runs_like_a_sql_job(system, monkeypatch):
    monkeypatch.setattr(db2i, "jdbc_connect", system["connect"])
    tmp = system["tmp"]
    ring = tmp / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    store_url = f"sqlite:///{tmp / 'store.db'}"
    store_mod.migrate(store_url)
    store = Store(store_url)
    keyring = load_keyring(str(ring))
    job = _job(system, sample_rows=50, include=["CUSTOMERS", "SETTINGS"])
    assert isinstance(build_connector(job, keyring), Db2iConnector)
    config = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)
    try:
        outcome = run_job(job, store=store, pipeline=Pipeline(), keyring=keyring,
                          settings=Settings(provider="none", ocr=False), config=config)
        assert outcome.status == "completed"
        source_id = store.ensure_source(job.name, "db2i")
        assets = {a.locator: a for a in store.assets_for_source(source_id)}
        customers = assets["CUST_LIB.CUSTOMERS"]
        assert customers.coverage == "sampled:50/300"
        assert customers.asset_metadata["column_labels"]["EMAIL"] == ["EMAIL"]
        findings = store.findings_for_source(source_id)
        assert {f.structural_path for f in findings if f.entity == "EMAIL"} == {"sql/EMAIL"}

        system["conn"].db.execute('ALTER TABLE "CUST_LIB"."SETTINGS" ADD COLUMN "OWNER" VARCHAR')
        outcome = run_job(job, store=store, pipeline=Pipeline(), keyring=keyring,
                          settings=Settings(provider="none", ocr=False), config=config)
        assert outcome.summary["schema_drift"]["tables_changed"] == 1
    finally:
        store.close()


def test_the_job_validator_message_names_no_secret(system):
    with pytest.raises((ValueError, JobConfigError)) as raised:
        _job(system, host="bad host")
    assert PASSWORD not in str(raised.value)
