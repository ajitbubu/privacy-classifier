"""A transformed copy of a SQL source's tables (gap T27a; engine plan R-POL-6, R-POL-7,
acceptance D5). The source is read only and never changes; the copy is a new table on a
second connection; a table that exists is never overwritten. Synthetic data only.

Runs on SQLite always; on PostgreSQL too when PII_TEST_POSTGRES_URL is set (the source in
the public schema, the copy in another schema of the same database), and on MySQL and MariaDB
when PII_TEST_MYSQL_URL and PII_TEST_MARIADB_URL are set (gap T57: the source in the URL's
database, the copy in another database of the same server).
"""

import datetime
import hashlib
import json
import os
import sys
import uuid

import pytest
import sqlalchemy as sa

from pii_app.jobs.jobs import Job, JobConfigError, load_job
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.transform.sql_copy import TransformError, transform_job

EMAIL = "asha.rao@example.org"
KEY = bytes(range(32))


def admin_engine(url: str) -> sa.Engine:
    """The tests' own connection. On MySQL and MariaDB (gap T57) with ANSI_QUOTES, so the raw
    SQL here quotes names with double quotes on every engine."""
    if url.startswith(("mysql", "mariadb")):
        return sa.create_engine(url, connect_args={
            "init_command": "SET SESSION sql_mode = CONCAT(@@sql_mode, ',ANSI_QUOTES')"})
    return sa.create_engine(url)


SERVERS = {"postgres": "PII_TEST_POSTGRES_URL", "mysql": "PII_TEST_MYSQL_URL",
           "mariadb": "PII_TEST_MARIADB_URL"}


def drop_schema(conn: sa.Connection, name: str) -> None:
    if conn.dialect.name == "postgresql":
        conn.execute(sa.text(f'DROP SCHEMA IF EXISTS "{name}" CASCADE'))
    else:  # MySQL, MariaDB: a schema is a database
        conn.execute(sa.text(f'DROP DATABASE IF EXISTS "{name}"'))


def _source_rows():
    return [
        {"id": 1, "name": "Ticket 1", "email": EMAIL, "joined": datetime.date(2020, 1, 2),
         "note": f"Call back, or write to {EMAIL}", "photo": b"\x89PNG"},
        {"id": 2, "name": "Ticket 2", "email": "sam.lee@example.net", "joined": None,
         "note": "nothing here", "photo": None},
        {"id": 3, "name": "Ticket 3", "email": None, "joined": datetime.date(2021, 5, 6),
         "note": "", "photo": b"\x00"},
    ]


def _make_source(url: str, tables=("tickets", "contacts")):
    engine = admin_engine(url)
    meta = sa.MetaData()
    made = []
    for name in tables:
        made.append(sa.Table(name, meta, sa.Column("id", sa.Integer, primary_key=True),
                             sa.Column("name", sa.String(50)), sa.Column("email", sa.String(100)),
                             sa.Column("joined", sa.Date), sa.Column("note", sa.Text),
                             sa.Column("photo", sa.LargeBinary)))
    meta.drop_all(engine)
    meta.create_all(engine)
    with engine.begin() as conn:
        for table in made:
            conn.execute(table.insert(), _source_rows())
        if engine.dialect.name == "sqlite":
            conn.execute(sa.text("CREATE VIEW recent AS SELECT id, email FROM tickets"))
        else:
            conn.execute(sa.text("CREATE OR REPLACE VIEW recent AS SELECT id, email FROM tickets"))
    engine.dispose()


def _snapshot(url: str) -> str:
    """Every row of every source table, hashed: the proof the source is unchanged."""
    engine = admin_engine(url)
    digest = hashlib.sha256()
    with engine.connect() as conn:
        for name in ("contacts", "tickets"):
            for row in conn.execute(sa.text(f'SELECT * FROM "{name}" ORDER BY id')):
                digest.update(repr(tuple(row)).encode())
    engine.dispose()
    return digest.hexdigest()


@pytest.fixture(params=["sqlite", "postgres", "mysql", "mariadb"])
def env(request, tmp_path):
    schema, home = None, "main"  # home: the schema the source reads
    if request.param == "sqlite":
        source, target = f"sqlite:///{tmp_path / 'source.db'}", f"sqlite:///{tmp_path / 'copy.db'}"
    else:
        base = os.getenv(SERVERS[request.param])
        if not base:
            pytest.skip(f"{SERVERS[request.param]} not set")
        source = target = base
        schema = f"copy_{uuid.uuid4().hex[:8]}"
        home = "public" if request.param == "postgres" else sa.engine.make_url(base).database
    _make_source(source)
    (tmp_path / "source.url").write_text(source)
    (tmp_path / "target.url").write_text(target)
    yield {"tmp": tmp_path, "source": source, "target": target, "schema": schema, "home": home}
    engine = admin_engine(source)
    with engine.begin() as conn:
        conn.execute(sa.text('DROP VIEW IF EXISTS "recent"'))
        for name in ("tickets", "contacts"):
            conn.execute(sa.text(f'DROP TABLE IF EXISTS "{name}"'))
        if schema:
            drop_schema(conn, schema)
    engine.dispose()


def _job(env, **transform) -> Job:
    return Job.model_validate({
        "version": 1, "name": "copyjob",
        "source": {"kind": "sql", "url_secret": str(env["tmp"] / "source.url"),
                   # the CI database is shared with other tests' tables
                   "include": ["tickets", "contacts", "recent"]},
        "transform": {"target_url_secret": str(env["tmp"] / "target.url"),
                      "target_schema": env["schema"], **transform}})


def _settings(env, key: bool = False) -> Settings:
    path = None
    if key:
        path = env["tmp"] / "pseudonym.key"
        path.write_bytes(KEY)
        path.chmod(0o600)
    return Settings(provider="none", ocr=False, pseudonym_key_file=str(path) if path else None)


def _copy(env, name: str) -> list[dict]:
    engine = admin_engine(env["target"])
    table = sa.Table(name, sa.MetaData(), schema=env["schema"], autoload_with=engine)
    with engine.connect() as conn:
        rows = [dict(row._mapping) for row in conn.execute(sa.select(table).order_by(table.c.id))]
    engine.dispose()
    return rows


# gap T27a
def test_every_table_is_copied_with_found_values_transformed(env):
    before = _snapshot(env["source"])
    summary = transform_job(_job(env), Pipeline(), _settings(env))
    assert _snapshot(env["source"]) == before  # the source is unchanged
    assert summary["tables_written"] == 2 and summary["tables_refused"] == {}
    assert summary["views_skipped"] == 1 and summary["rows_written"] == 6
    assert summary["entities"]["EMAIL"] == 6 and summary["binary_columns_emptied"] == 2
    rows = _copy(env, "tickets")
    assert [r["id"] for r in rows] == [1, 2, 3]  # not transformed: copied as they are
    assert rows[0]["email"] == "[EMAIL ADDRESS]" and rows[1]["email"] == "[EMAIL ADDRESS]"
    assert rows[0]["note"] == "Call back, or write to [EMAIL ADDRESS]"  # inside the cell
    assert rows[2]["email"] is None and rows[1]["joined"] is None  # NULL stays NULL
    assert str(rows[0]["joined"]).startswith("2020-01-02")
    assert all(r["photo"] is None for r in rows)  # binary: never scanned, never copied
    assert EMAIL not in json.dumps(rows, default=str) and EMAIL not in json.dumps(summary)


# gap T27a (acceptance D5): the same value gets the same pseudonym in every table.
def test_pseudonyms_join_across_tables(env):
    summary = transform_job(_job(env, styles={"EMAIL": "pseudonymize"}), Pipeline(),
                            _settings(env, key=True))
    assert summary["tables_written"] == 2
    tickets, contacts = _copy(env, "tickets"), _copy(env, "contacts")
    assert tickets[0]["email"].startswith("[EMAIL ADDRESS ") and tickets[0]["email"] == contacts[0]["email"]
    assert tickets[0]["email"] != tickets[1]["email"]
    assert tickets[0]["note"].endswith(tickets[0]["email"])  # the same value in a sentence


# gap T27a, T27b: a copy is never written over a table this job did not write.
def test_only_this_jobs_own_copies_are_replaced(env):
    first = transform_job(_job(env), Pipeline(), _settings(env))
    assert first["tables_written"] == 2 and first["tables_replaced"] == 0
    # The same job again: its own tables are replaced, in one transaction each.
    again = transform_job(_job(env, style="blackout"), Pipeline(), _settings(env))
    assert again["tables_written"] == 2 and again["tables_replaced"] == 2
    assert _copy(env, "tickets")[0]["email"] == "█" * len(EMAIL)
    # Another job writing to the same place: refused, and the copies stay as they are.
    other = _job(env, style="label").model_copy(update={"name": "otherjob"})
    refused = transform_job(other, Pipeline(), _settings(env))
    assert refused["tables_written"] == 0 and refused["tables_refused"] == {"target_table_exists": 2}
    assert _copy(env, "tickets")[0]["email"] == "█" * len(EMAIL)


# gap T27b: a table nobody registered is never touched, even by the job of the same name.
def test_a_table_someone_else_made_is_refused(env):
    engine = admin_engine(env["target"])
    with engine.begin() as conn:
        if env["schema"]:
            conn.execute(sa.text(f'CREATE SCHEMA "{env["schema"]}"'))
        theirs = sa.Table("tickets", sa.MetaData(), sa.Column("id", sa.Integer), schema=env["schema"])
        theirs.create(conn)
        conn.execute(theirs.insert().values(id=42))
    engine.dispose()
    summary = transform_job(_job(env), Pipeline(), _settings(env))
    assert summary["tables_written"] == 1 and summary["tables_refused"] == {"target_table_exists": 1}
    assert _copy(env, "tickets") == [{"id": 42}]


# gap T27a: a number column whose values are replaced by text becomes text in the copy.
def test_a_transformed_cell_in_a_typed_column_makes_the_column_text(env):
    engine = admin_engine(env["source"])
    meta = sa.MetaData()
    cards = sa.Table("contacts", meta, sa.Column("id", sa.Integer, primary_key=True),
                     sa.Column("card", sa.BigInteger), sa.Column("visits", sa.Integer))
    with engine.begin() as conn:
        conn.execute(sa.text('DROP TABLE "contacts"'))
    meta.create_all(engine)
    with engine.begin() as conn:
        conn.execute(cards.insert(), [{"id": 1, "card": 4111111111111111, "visits": 7},
                                      {"id": 2, "card": None, "visits": 9}])
    engine.dispose()
    summary = transform_job(_job(env, style="partial"), Pipeline(), _settings(env))
    assert summary["tables_written"] == 2 and summary["columns_as_text"] == 1
    assert summary["entities"]["PAYMENT_CARD"] == 1
    rows = _copy(env, "contacts")
    assert rows[0]["card"] == "************1111" and rows[1]["card"] is None
    assert rows[0]["visits"] == 7 and isinstance(rows[0]["visits"], int)  # untouched: typed
    target = admin_engine(env["target"])
    types = {c["name"]: c["type"] for c in sa.inspect(target).get_columns("contacts", schema=env["schema"])}
    target.dispose()
    assert isinstance(types["card"], sa.Text) and isinstance(types["visits"], sa.Integer)


# gap T27a
def test_refusals_before_anything_is_written(env, tmp_path):
    with pytest.raises(TransformError, match="pseudonym_key_not_configured"):
        transform_job(_job(env, style="hash"), Pipeline(), _settings(env))
    for bad, code in (({"style": "rot13"}, "unknown_style"),
                      ({"styles": {"NOT_A_TYPE": "label"}}, "unknown_data_type")):
        with pytest.raises(TransformError, match=code):
            transform_job(_job(env, **bad), Pipeline(), _settings(env))
    (env["tmp"] / "missing.url").unlink(missing_ok=True)
    with pytest.raises(TransformError, match="target_url_secret_unreadable"):
        transform_job(_job(env, target_url_secret=str(env["tmp"] / "missing.url")), Pipeline(),
                      _settings(env))
    oracle = env["tmp"] / "oracle.url"  # gap T61: Oracle is a source only
    oracle.write_text("oracle://u:p@db.internal/?service_name=s")
    with pytest.raises(TransformError, match="target_engine_unsupported"):
        transform_job(_job(env, target_url_secret=str(oracle)), Pipeline(), _settings(env))
    oracle.write_text("mssql://u:p@db.internal/crm")  # gap T62: SQL Server too
    with pytest.raises(TransformError, match="target_engine_unsupported"):
        transform_job(_job(env, target_url_secret=str(oracle)), Pipeline(), _settings(env))
    oracle.write_text("hana://u:p@db.internal:30015")  # gap T104: SAP HANA too
    with pytest.raises(TransformError, match="target_engine_unsupported"):
        transform_job(_job(env, target_url_secret=str(oracle)), Pipeline(), _settings(env))
    engine = admin_engine(env["target"])
    names = sa.inspect(engine).get_table_names(schema=env["schema"]) if (
        env["schema"] is None or sa.inspect(engine).has_schema(env["schema"])) else []
    engine.dispose()
    assert names == []


# gap T27a: the copy may never land where the source is read.
def test_the_source_schema_is_never_the_target(env):
    (env["tmp"] / "same.url").write_text(env["source"])
    j = _job(env, target_url_secret=str(env["tmp"] / "same.url"), target_schema=None)
    before = _snapshot(env["source"])
    with pytest.raises(TransformError, match="target_is_the_source"):
        transform_job(j, Pipeline(), _settings(env))
    assert _snapshot(env["source"]) == before



# gap T57: on MySQL and MariaDB a schema is a database, so a target URL that names a database
# the source reads is the source, whatever database the source's own URL names, and whether it
# says mysql:// or mariadb:// (the MariaDB server's source URL says mariadb://).
def test_a_mysql_target_database_the_source_reads_is_refused(env):
    if not env["source"].startswith(("mysql", "mariadb")):
        pytest.skip("MySQL and MariaDB only")
    other = f"read_{uuid.uuid4().hex[:8]}"
    engine = admin_engine(env["source"])
    with engine.begin() as conn:
        conn.execute(sa.schema.CreateSchema(other))
    engine.dispose()
    try:
        url = sa.engine.make_url(env["source"]).set(database=other, drivername="mysql+pymysql")
        (env["tmp"] / "other.url").write_text(url.render_as_string(hide_password=False))
        j = _job(env, target_url_secret=str(env["tmp"] / "other.url"), target_schema=None)
        j.source.schemas = [env["home"], other]
        before = _snapshot(env["source"])
        with pytest.raises(TransformError, match="target_is_the_source"):
            transform_job(j, Pipeline(), _settings(env))
        assert _snapshot(env["source"]) == before
    finally:
        engine = admin_engine(env["source"])
        with engine.begin() as conn:
            drop_schema(conn, other)
        engine.dispose()

# gap T27a
def test_the_job_file_section(tmp_path):
    base = {"version": 1, "name": "j", "source": {"kind": "sql", "url_secret": "s"},
            "transform": {"target_url_secret": "t"}}
    assert Job.model_validate(base).transform.style == "label"
    for bad in ({**base, "source": {"kind": "fs", "root": "/data"}},
                {**base, "transform": {"target_url_secret": "t", "target_schema": "x; drop"}},
                {**base, "transform": {"target_url_secret": "t", "secret": 1}}):
        path = tmp_path / "job.yaml"
        path.write_text(json.dumps(bad))
        with pytest.raises(JobConfigError):
            load_job(str(path))


# gap T27a
def test_the_command_prints_counts_only(env, monkeypatch, capsys):
    from pii_app import cli

    path = env["tmp"] / "job.yaml"
    path.write_text(json.dumps(_job(env).model_dump()))
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setenv("PII_OCR", "off")
    monkeypatch.delenv("PII_PSEUDONYM_KEY_FILE", raising=False)
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "transform", "--job", str(path)])
    with pytest.raises(SystemExit) as done:
        cli.main()
    assert done.value.code == 0
    printed = capsys.readouterr().out
    assert json.loads(printed)["tables_written"] == 2
    assert EMAIL not in printed and "tickets" not in printed and "url" not in printed


def _run(env, job: Job, settings: Settings):
    from pii_app.audit.keys import load_keyring
    from pii_app.jobs.jobs import RunnerConfig, run_job
    from pii_app.store import store as store_mod
    from pii_app.store.store import Store

    ring = env["tmp"] / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": "ab" * 32}}))
    url = f"sqlite:///{env['tmp'] / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    try:
        return run_job(job, store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),
                       settings=settings,
                       config=RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120,
                                           claim_ttl_seconds=300))
    finally:
        store.close()


# gap T27b: the copy after each completed scheduled run, replacing its own tables.
def test_a_scheduled_run_writes_the_copy_after_it_completes(env):
    scheduled = _job(env, after_each_run=True)
    first = _run(env, scheduled, _settings(env))
    assert (first.status, first.exit_code) == ("completed", 0)
    assert first.summary["transform"]["ok"] is True
    assert first.summary["transform"]["tables_written"] == 2
    second = _run(env, scheduled, _settings(env))
    assert second.summary["transform"]["tables_replaced"] == 2
    assert _copy(env, "tickets")[0]["email"] == "[EMAIL ADDRESS]"
    assert EMAIL not in json.dumps(second.summary)

    # Without the option, a run writes no copy.
    plain = _run(env, _job(env), _settings(env))
    assert "transform" not in plain.summary


# gap T27b: a failed copy is in the run's summary and exit code; the scan's status stays.
def test_a_failed_copy_does_not_change_what_the_scan_found(env):
    broken = _job(env, after_each_run=True, style="hash")  # no pseudonym key
    outcome = _run(env, broken, _settings(env))
    assert outcome.status == "completed"
    assert outcome.summary["transform"] == {"ok": False, "error": "pseudonym_key_not_configured"}
    assert outcome.exit_code != 0


def _policy_file(env, text: str) -> str:
    path = env["tmp"] / "policy.yaml"
    path.write_text(text)
    return str(path)


# gap T44: a policy file decides each finding's action in a SQL copy.
def test_a_policy_decides_each_findings_action(env):
    policy = _policy_file(env, """version: 1
default_action: redact
rules:
  - match: { label: EMAIL, jurisdiction: GDPR }
    action: allow
  - match: { label: EMAIL, source_type: postgres }
    action: mask
    params: { keep_last: 4 }
""")
    kept = transform_job(_job(env, policy=policy, jurisdiction="GDPR"), Pipeline(), _settings(env))
    assert kept["tables_written"] == 2 and kept["findings_allowed"] == 6
    assert _copy(env, "tickets")[0]["email"] == EMAIL  # allowed: copied as it is
    masked = transform_job(_job(env, policy=policy), Pipeline(), _settings(env))
    assert masked["tables_replaced"] == 2 and masked["findings_allowed"] == 0
    first = _copy(env, "tickets")[0]
    assert first["email"].endswith(".org") and "asha" not in first["email"] and "*" in first["email"]


# gap T44: a policy replaces the style list, and is checked before anything is written.
def test_a_policy_is_checked_before_the_copy(env):
    with pytest.raises(Exception, match="policy replaces"):
        _job(env, policy="p.yaml", style="label")
    with pytest.raises(Exception, match="jurisdiction only applies"):
        _job(env, jurisdiction="GDPR")
    vault = _policy_file(env, "version: 1\nrules:\n  - match: { label: US_SSN }\n    action: tokenize\n")
    with pytest.raises(TransformError, match="tokenize_not_for_sql_copies"):
        transform_job(_job(env, policy=vault), Pipeline(), _settings(env))
    files_only = _policy_file(env, "version: 1\nrules:\n  - match: { label: US_SSN, source_type: file }\n"
                                   "    action: tokenize\n")
    assert transform_job(_job(env, policy=files_only), Pipeline(), _settings(env))["tables_written"] == 2
    keyed = _policy_file(env, "version: 1\ndefault_action: hash\n")
    with pytest.raises(TransformError, match="pseudonym_key_not_configured"):
        transform_job(_job(env, policy=keyed), Pipeline(), _settings(env))
    broken = _policy_file(env, "version: 1\nrules:\n  - action: shred\n")
    with pytest.raises(TransformError, match="policy_invalid"):
        transform_job(_job(env, policy=broken), Pipeline(), _settings(env))


def _target_tables(env) -> tuple[set[str], dict[str, str]]:
    """(tables in the target schema, registry: table -> job)."""
    from pii_app.transform.sql_copy import REGISTRY

    engine = admin_engine(env["target"])
    try:
        names = set(sa.inspect(engine).get_table_names(schema=env["schema"]))
        registry = sa.Table(REGISTRY, sa.MetaData(), schema=env["schema"], autoload_with=engine)
        with engine.connect() as conn:
            owners = {row.table_name: row.job for row in conn.execute(sa.select(registry))}
    finally:
        engine.dispose()
    return names, owners


# gap T52e: a copy of a table the source no longer lists is dropped; only this job's copies,
# and never when the source lists nothing at all.
def test_copies_of_tables_that_left_the_source_are_dropped(env):
    assert transform_job(_job(env), Pipeline(), _settings(env))["tables_dropped"] == 0
    engine = admin_engine(env["target"])
    with engine.begin() as conn:  # another job's copy, registered as its own
        from pii_app.transform.sql_copy import _registry

        legacy = sa.Table("legacy", sa.MetaData(), sa.Column("id", sa.Integer), schema=env["schema"])
        legacy.create(conn)
        conn.execute(_registry(env["schema"]).insert().values(table_name="legacy", job="otherjob",
                                                              written_ms=1))
    engine.dispose()

    nothing = _job(env)
    nothing.source.include = ["no_such_table"]  # lists nothing: a mistyped schema looks the same
    assert transform_job(nothing, Pipeline(), _settings(env))["tables_dropped"] == 0
    assert {"tickets", "contacts"} <= _target_tables(env)[0]

    fewer = _job(env)
    fewer.source.include = ["tickets", "recent"]  # contacts is no longer selected
    summary = transform_job(fewer, Pipeline(), _settings(env))
    assert summary["tables_dropped"] == 1 and summary["tables_written"] == 1
    names, owners = _target_tables(env)
    assert "contacts" not in names and "contacts" not in owners
    assert {"tickets", "legacy"} <= names and owners["legacy"] == "otherjob"


# gap T52e (/review of PR #8): a table the source still lists but this run refused keeps its
# last copy and its registry row; only a table the source stopped listing is dropped.
def test_a_refused_table_keeps_its_last_copy(env, monkeypatch):
    from pii_app.transform import sql_copy

    transform_job(_job(env), Pipeline(), _settings(env))
    real = sql_copy.transform_table

    def refuse_contacts(table, *args, **kwargs):
        if table.name == "contacts":
            raise TransformError("sql_read_failed")
        return real(table, *args, **kwargs)

    monkeypatch.setattr(sql_copy, "transform_table", refuse_contacts)
    summary = transform_job(_job(env), Pipeline(), _settings(env))
    assert summary["tables_refused"] == {"sql_read_failed": 1}
    assert summary["tables_dropped"] == 0
    names, owners = _target_tables(env)
    assert "contacts" in names and owners["contacts"] == "copyjob"


# Regression (gap T52e; /review of PR #8, TODOS: transform drops copies): a schema of the
# job that holds nothing at all (as after a lost privilege) dropped the copies of its tables;
# now no copy is dropped that run, and the kept ones are counted.
def test_a_schema_that_lists_nothing_drops_no_copy(env):
    transform_job(_job(env), Pipeline(), _settings(env))
    empty = "temp"  # SQLite's temporary schema: there, and empty
    if env["schema"]:
        empty = f"empty_{uuid.uuid4().hex[:8]}"
        engine = admin_engine(env["source"])
        with engine.begin() as conn:
            conn.execute(sa.schema.CreateSchema(empty))
        engine.dispose()
    try:
        both = _job(env)
        both.source.schemas = [env["home"], empty]
        both.source.include = ["*tickets", "*recent"]  # contacts is no longer selected
        summary = transform_job(both, Pipeline(), _settings(env))
        assert summary["tables_written"] == 1, summary
        assert summary["tables_dropped"] == 0 and summary["tables_kept_unlisted"] == 1
        names, owners = _target_tables(env)
        assert "contacts" in names and owners["contacts"] == "copyjob"

        nothing = _job(env)
        nothing.source.include = ["no_such_table"]  # the whole source lists nothing
        summary = transform_job(nothing, Pipeline(), _settings(env))
        assert summary["tables_dropped"] == 0 and summary["tables_kept_unlisted"] == 2
    finally:
        if env["schema"]:
            engine = admin_engine(env["source"])
            with engine.begin() as conn:
                drop_schema(conn, empty)
            engine.dispose()


# Regression (gap T52e; /review of PR #8): a failed drop failed the whole transform after its
# tables were written; now it is counted and the run's summary still comes back.
def test_a_failed_drop_is_counted_not_fatal(env, monkeypatch):
    transform_job(_job(env), Pipeline(), _settings(env))
    real = sa.Table.drop

    def fail_contacts(self, *args, **kwargs):
        if self.name == "contacts":
            raise sa.exc.OperationalError("DROP", {}, Exception("locked"))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(sa.Table, "drop", fail_contacts)
    fewer = _job(env)
    fewer.source.include = ["tickets", "recent"]
    summary = transform_job(fewer, Pipeline(), _settings(env))
    assert summary["tables_written"] == 1 and summary["drop_failures"] == 1
    assert summary["tables_dropped"] == 0
    names, owners = _target_tables(env)
    assert "contacts" in names and owners["contacts"] == "copyjob"  # kept whole, as it was


# /review of PR #10: a registry that cannot be read is a failed drop too, never a lost run;
# and a failed drop makes the transform partial: ok false after a scheduled run, exit 1 from
# the command, the written tables and the summary kept.
def test_a_failed_drop_is_reported_partial(env, monkeypatch, capsys):
    from pii_app import cli
    from pii_app.transform import sql_copy

    transform_job(_job(env), Pipeline(), _settings(env))
    real = sql_copy._drop_orphans

    def missing(schema):  # reading it fails as a lost table or privilege would
        return sa.Table("no_such_registry", sa.MetaData(), sa.Column("table_name", sa.String),
                        sa.Column("job", sa.String), schema=schema)

    def unreadable_registry(*args, **kwargs):
        with monkeypatch.context() as patch:
            patch.setattr(sql_copy, "_registry", missing)
            return real(*args, **kwargs)

    monkeypatch.setattr(sql_copy, "_drop_orphans", unreadable_registry)
    fewer = _job(env)
    fewer.source.include = ["tickets", "recent"]
    summary = transform_job(fewer, Pipeline(), _settings(env))
    assert summary["tables_written"] == 1 and summary["drop_failures"] == 1
    assert summary["tables_dropped"] == 0 and "contacts" in _target_tables(env)[0]

    scheduled = _job(env, after_each_run=True)
    scheduled.source.include = ["tickets", "recent"]
    outcome = _run(env, scheduled, _settings(env))
    assert outcome.summary["transform"]["ok"] is False
    assert outcome.summary["transform"]["drop_failures"] == 1

    path = env["tmp"] / "job.yaml"
    path.write_text(json.dumps(fewer.model_dump()))
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setenv("PII_OCR", "off")
    monkeypatch.delenv("PII_PSEUDONYM_KEY_FILE", raising=False)
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "transform", "--job", str(path)])
    with pytest.raises(SystemExit) as done:
        cli.main()
    assert done.value.code == 1 and json.loads(capsys.readouterr().out)["drop_failures"] == 1
