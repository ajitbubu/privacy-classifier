"""A database read only while its replica keeps up (gap T142; infra R10: "throttle reads using
database health and replica lag"; the scale plan's T4 row, source health budgets). With a job's
max_replica_lag_seconds set, each table and each part of a table read in parts waits for the
replica to be within the limit (up to REPLICA_WAIT_SECONDS), then fails that table
(sql_replica_lagging) and the next run reads it; a connection that is not a replica stops the run.
Off by default. Runs on SQLite and the databases test_sql_connector.py names; a real PostgreSQL
standby with PII_TEST_POSTGRES_REPLICA_URL (its primary in PII_TEST_POSTGRES_PRIMARY_URL).
Invented values only."""

import math
import os
import time

import pytest
import sqlalchemy as sa
from pydantic import ValidationError
from test_sql_connector import assets, db_url, env, job, run  # noqa: F401

import pii_app.connectors.sql as sql_mod
from pii_app.jobs.jobs import Job


class Lags:
    """Stands in for the replica: the lag each check reads, the last one from then on."""

    def __init__(self, *lags):
        self.lags, self.asked = list(lags), 0

    def __call__(self, conn):
        self.asked += 1
        return self.lags.pop(0) if len(self.lags) > 1 else self.lags[0]


@pytest.fixture
def slept(monkeypatch):
    waits = []
    monkeypatch.setattr(sql_mod, "_sleep", waits.append)
    return waits


def sqlite_only(db_url):  # noqa: F811
    if not db_url.startswith("sqlite"):
        pytest.skip("the replica is stood in for; one engine is enough")


# gap T142: a replica within the limit is read; one behind is waited for, then read.
def test_a_lagging_replica_is_waited_for_then_read(env, db_url, monkeypatch, slept):  # noqa: F811
    sqlite_only(db_url)
    lags = Lags(30.0, 30.0, 2.0)
    monkeypatch.setattr(sql_mod, "_replica_lag", lags)
    j = job(env, max_replica_lag_seconds=10, include=["customers"])
    outcome = run(env, j)
    assert outcome.status == "completed" and outcome.summary["failures"] == {}
    assert slept == [sql_mod.REPLICA_POLL_SECONDS] * 2  # two waits, then within the limit
    by_locator, source_id = assets(env, j)
    assert by_locator["customers"].coverage == "partial:binary_columns_skipped"
    assert any(f.entity == "EMAIL" for f in env["store"].findings_for_source(source_id))


# gap T142: a replica that stays behind fails each table after the wait, never reads it.
def test_a_replica_that_stays_behind_fails_the_tables_and_reads_none(env, db_url, monkeypatch,  # noqa: F811
                                                                      slept):
    sqlite_only(db_url)
    monkeypatch.setattr(sql_mod, "_replica_lag", Lags(math.inf))  # replication stopped
    j = job(env, max_replica_lag_seconds=10, include=["customers", "settings"])
    outcome = run(env, j)
    assert outcome.status == "partial"
    assert outcome.summary["failures"] == {"sql_replica_lagging": 2}
    waits = sql_mod.REPLICA_WAIT_SECONDS // sql_mod.REPLICA_POLL_SECONDS
    assert slept == [sql_mod.REPLICA_POLL_SECONDS] * waits * 2
    _, source_id = assets(env, j)
    assert env["store"].findings_for_source(source_id) == []


# gap T142: a table read in parts asks before every part; a lag in the middle fails the table.
def test_each_part_waits_for_the_replica(env, db_url, monkeypatch, slept):  # noqa: F811
    sqlite_only(db_url)
    monkeypatch.setattr(sql_mod, "MAX_CELLS", 44)  # 10 rows a part: 31 parts (test_sql_parts.py)
    lags = Lags(0.0)
    monkeypatch.setattr(sql_mod, "_replica_lag", lags)
    j = job(env, mode="full", include=["customers"], max_replica_lag_seconds=10)
    assert run(env, j).status == "completed"
    assert lags.asked == 1 + 31  # the table's read, then each part
    monkeypatch.setattr(sql_mod, "_replica_lag", Lags(0.0, 0.0, 0.0, 0.0, math.inf))
    again = job(env, mode="full", include=["customers"], max_replica_lag_seconds=10)
    outcome = run(env, again)
    assert outcome.summary["failures"] == {"sql_replica_lagging": 1}
    by_locator, source_id = assets(env, again)
    assert by_locator["customers"].coverage == "failed:sql_replica_lagging"  # as a failed part
    assert env["store"].findings_for_source(source_id)  # the three parts read before it stay


# gap T142: a connection that is not a replica stops the run before any table is read.
def test_a_database_that_is_not_a_replica_stops_the_run(env, db_url):  # noqa: F811
    j = job(env, max_replica_lag_seconds=10, include=["customers"])
    outcome = run(env, j)
    expected = ("sql_not_a_replica" if db_url.startswith(("postgres", "mysql", "mariadb"))
                else "sql_replica_lag_unsupported")
    assert outcome.status == "failed" and outcome.summary["error"] == expected
    _, source_id = assets(env, j)
    assert env["store"].findings_for_source(source_id) == []


# gap T142: off by default; never below zero.
def test_the_limit_is_off_by_default_and_never_negative(tmp_path):
    source = {"kind": "sql", "url_secret": str(tmp_path / "u")}
    assert Job.model_validate({"version": 1, "name": "d", "source": source}
                              ).source.max_replica_lag_seconds is None
    with pytest.raises(ValidationError):
        Job.model_validate({"version": 1, "name": "d",
                            "source": {**source, "max_replica_lag_seconds": -1}})


REPLICA = os.getenv("PII_TEST_POSTGRES_REPLICA_URL")
PRIMARY = os.getenv("PII_TEST_POSTGRES_PRIMARY_URL")


# gap T142: a real standby: read while caught up; with replay paused behind a write, lagging.
@pytest.mark.skipif(not (REPLICA and PRIMARY), reason="PII_TEST_POSTGRES_REPLICA_URL not set")
def test_a_real_standby_is_read_while_caught_up_and_refused_while_behind(env, db_url,  # noqa: F811
                                                                          monkeypatch, tmp_path):
    sqlite_only(db_url)  # the store and fixtures are SQLite's; the source is the standby
    primary, standby = sa.create_engine(PRIMARY), sa.create_engine(REPLICA)
    with primary.begin() as conn:
        conn.execute(sa.text("DROP TABLE IF EXISTS replicated"))
        conn.execute(sa.text("CREATE TABLE replicated (id INTEGER PRIMARY KEY, email TEXT)"))
        conn.execute(sa.text("INSERT INTO replicated SELECT n, 'user' || n || '@example.com' "
                             "FROM generate_series(1, 20) n"))
    secret = tmp_path / "standby.url"
    secret.write_text(REPLICA)
    source = {"kind": "sql", "url_secret": str(secret), "include": ["replicated"],
              "max_replica_lag_seconds": 5}
    try:
        for _ in range(50):  # the standby replays the table
            with standby.connect() as conn:
                if conn.execute(sa.text("SELECT to_regclass('replicated')")).scalar():
                    break
            time.sleep(0.2)
        caught_up = Job.model_validate({"version": 1, "name": "standby1", "source": source})
        assert run(env, caught_up).status == "completed"
        with standby.connect() as conn:
            conn.execute(sa.text("SELECT pg_wal_replay_pause()"))
        time.sleep(6)  # the last replayed transaction is now older than the limit
        with primary.begin() as conn:
            conn.execute(sa.text("INSERT INTO replicated VALUES (21, 'late@example.com')"))
        time.sleep(1)  # received, not replayed
        monkeypatch.setattr(sql_mod, "REPLICA_WAIT_SECONDS", 0)
        behind = Job.model_validate({"version": 1, "name": "standby2", "source": source})
        outcome = run(env, behind)
        assert outcome.summary["failures"] == {"sql_replica_lagging": 1}
    finally:
        with standby.connect() as conn:
            conn.execute(sa.text("SELECT pg_wal_replay_resume()"))
        with primary.begin() as conn:
            conn.execute(sa.text("DROP TABLE IF EXISTS replicated"))
        primary.dispose()
        standby.dispose()


# gap T142: a standby whose WAL receiver lost its primary has replayed all it received, so the
# two positions match; it is behind all the same, by the time since it last replayed.
@pytest.mark.skipif(not (REPLICA and PRIMARY), reason="PII_TEST_POSTGRES_REPLICA_URL not set")
def test_a_standby_that_lost_its_primary_is_behind():
    primary, standby = sa.create_engine(PRIMARY), sa.create_engine(REPLICA)
    with primary.begin() as conn:
        conn.execute(sa.text("CREATE TABLE IF NOT EXISTS heartbeat (n INTEGER)"))
        conn.execute(sa.text("INSERT INTO heartbeat VALUES (1)"))
    with standby.connect() as conn:
        conninfo = conn.execute(sa.text("SHOW primary_conninfo")).scalar()
    try:
        for _ in range(50):  # caught up: everything received is replayed
            with standby.connect() as conn:
                if conn.execute(sa.text("SELECT to_regclass('heartbeat')")).scalar() \
                        and sql_mod._replica_lag(conn) == 0:
                    break
            time.sleep(0.2)
        with standby.connect() as conn:
            assert sql_mod._replica_lag(conn) == 0  # connected and idle: none behind
        with standby.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(sa.text("ALTER SYSTEM SET primary_conninfo = ''"))
            conn.execute(sa.text("SELECT pg_reload_conf()"))
        for _ in range(50):  # the receiver stops
            with standby.connect() as conn:
                if not conn.execute(sa.text("SELECT count(*) FROM pg_stat_wal_receiver")).scalar():
                    break
            time.sleep(0.2)
        time.sleep(1.5)
        with standby.connect() as conn:
            assert sql_mod._replica_lag(conn) > 1
    finally:
        with standby.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            quoted = conninfo.replace("'", "''")  # ALTER SYSTEM takes no bound parameter
            conn.execute(sa.text(f"ALTER SYSTEM SET primary_conninfo = '{quoted}'"))
            conn.execute(sa.text("SELECT pg_reload_conf()"))
        with primary.begin() as conn:
            conn.execute(sa.text("DROP TABLE IF EXISTS heartbeat"))
        primary.dispose()
        standby.dispose()


# gap T142: MySQL and MariaDB with several replication channels: the most behind of them.
def test_the_most_behind_channel_is_the_lag():
    class Rows:
        def __init__(self, rows):
            self.rows = rows

        def mappings(self):
            return self

        def all(self):
            return self.rows

    class Conn:
        def __init__(self, rows):
            self.dialect = type("D", (), {"name": "mysql"})()
            self.rows = rows

        def execute(self, statement):
            return Rows(self.rows)

    assert sql_mod._replica_lag(Conn([])) is None
    assert sql_mod._replica_lag(Conn([{"Seconds_Behind_Source": 3},
                                      {"Seconds_Behind_Source": 40}])) == 40
    assert sql_mod._replica_lag(Conn([{"Seconds_Behind_Master": 3},
                                      {"Seconds_Behind_Master": None}])) == math.inf
