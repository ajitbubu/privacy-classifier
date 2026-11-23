"""Sources saved in the web UI (web W24) against real servers: the form's fields become a
working connection (the URL built on the server, TLS as chosen), Test Connection, and the
worker's run with credentials held in memory. PostgreSQL, MySQL, MariaDB and MongoDB run
when PII_TEST_POSTGRES_URL, PII_TEST_MYSQL_URL, PII_TEST_MARIADB_URL and
PII_TEST_MONGODB_URL are set (disposable servers: docker postgres:16-alpine, mysql:8.4,
mariadb:11, mongo:7); SFTP runs against a local paramiko server. Invented values only."""

import json
import os
import secrets

import pytest
import sqlalchemy as sa

from pii_app.audit.keys import SourceKey, load_keyring
from pii_app.jobs import saved
from pii_app.jobs.jobs import RunnerConfig
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

pytest.importorskip("paramiko")
from test_sftp_connector import server  # noqa: E402, F401  (fixture: a local SFTP server)

KEY = SourceKey(secrets.token_bytes(32))
SETTINGS = Settings(provider="none", ocr=False)
CONFIG = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)
SERVERS = {"postgresql": "PII_TEST_POSTGRES_URL", "mysql": "PII_TEST_MYSQL_URL",
           "mariadb": "PII_TEST_MARIADB_URL"}


@pytest.fixture
def ring(tmp_path):
    path = tmp_path / "ring.json"
    path.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    return load_keyring(str(path))


def _store(tmp_path):
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    return Store(url)


@pytest.fixture(params=list(SERVERS))
def database(request):
    """A table with invented values on the server, and the form an admin would fill in."""
    url = os.getenv(SERVERS[request.param])
    if not url:
        pytest.skip(f"{SERVERS[request.param]} not set")
    parsed = sa.engine.make_url(url)
    engine = sa.create_engine(url)
    table = f"w24_{secrets.token_hex(4)}"
    with engine.begin() as conn:
        conn.execute(sa.text(f"CREATE TABLE {table} (id INT PRIMARY KEY, email VARCHAR(80))"))
        conn.execute(sa.text(f"INSERT INTO {table} VALUES (1, 'asha.rao@example.com')"))
    form = {"engine": request.param, "host": parsed.host, "port": parsed.port,
            "database": parsed.database, "username": parsed.username,
            # the Docker PostgreSQL has no TLS; MySQL and MariaDB have a self-signed certificate
            "tls": "off" if request.param == "postgresql" else "require",
            "include": [table]}
    yield {"form": form, "password": parsed.password, "table": table, "kind": request.param}
    with engine.begin() as conn:
        conn.execute(sa.text(f"DROP TABLE {table}"))
    engine.dispose()


# web W24: the fields make a working connection; Test Connection lists and reads one table.
def test_a_database_form_connects_and_tests(database, ring):
    form, creds = saved.parse("sql", database["form"], {"password": database["password"]})
    assert saved.test_draft("sql", form, creds, SETTINGS, ring) == {
        "ok": True, "assets": 1, "more": False, "code": None}
    wrong = saved.test_draft("sql", form, {"password": "not-the-password"}, SETTINGS, ring)
    assert wrong == {"ok": False, "code": "sql_connect_failed"}


# web W24: "verify" checks the certificate: a self-signed one (MySQL, MariaDB in Docker) or
# none at all (PostgreSQL in Docker) fails; nothing falls back to an unchecked connection.
def test_verify_refuses_a_server_it_cannot_check(database, ring):
    form, creds = saved.parse("sql", {**database["form"], "tls": "verify"},
                              {"password": database["password"]})
    try:
        result = saved.test_draft("sql", form, creds, SETTINGS, ring)
    except saved.SavedSourceError as exc:  # no system CA bundle on this machine
        assert exc.code == "source_tls_ca_missing"
        return
    assert result == {"ok": False, "code": "sql_connect_failed"}


# web W24: the worker runs a saved database source; findings land as for a job file's.
def test_the_worker_runs_a_saved_database(database, ring, tmp_path):
    store = _store(tmp_path)
    form, creds = saved.parse("sql", database["form"], {"password": database["password"]})
    store.add_saved_source("crm", "sql", None, "alex", True, settings=form,
                           credentials=saved.seal(KEY, "crm", "sql", creds))
    scans = saved.SavedScans(store, Pipeline(), ring, SETTINGS, lambda: None, config=CONFIG,
                             source_key=KEY)
    assert scans.run_once() is True
    source_id = store.ensure_source("crm", "sql")
    findings = store.findings_for_source(source_id)
    assert {f.entity for f in findings} == {"EMAIL"}
    assert [e["action"] for e in store.source_events("crm")] == ["scan_requested", "created"]
    store.close()


@pytest.fixture
def mongo():
    url = os.getenv("PII_TEST_MONGODB_URL")
    if not url:
        pytest.skip("PII_TEST_MONGODB_URL not set")
    pymongo = pytest.importorskip("pymongo")
    client = pymongo.MongoClient(url, serverSelectionTimeoutMS=5000)
    name = f"w24_{secrets.token_hex(4)}"
    client[name].people.insert_one({"contact": {"email": "sam.lee@example.net"}})
    parsed = sa.engine.make_url(url.replace("mongodb://", "mongodb+pymongo://", 1))
    yield {"form": {"host": parsed.host, "port": parsed.port, "username": parsed.username,
                    "auth_database": "admin", "tls": "off", "databases": [name]},
           "password": parsed.password}
    client.drop_database(name)
    client.close()


def test_a_mongodb_form_connects_and_tests(mongo, ring):
    form, creds = saved.parse("mongodb", mongo["form"], {"password": mongo["password"]})
    assert saved.test_draft("mongodb", form, creds, SETTINGS, ring) == {
        "ok": True, "assets": 1, "more": False, "code": None}
    wrong = saved.test_draft("mongodb", form, {"password": "nope"}, SETTINGS, ring)
    assert wrong == {"ok": False, "code": "mongodb_auth_failed"}


# web W24: an SFTP host key is fetched for the admin to confirm; once pinned the test
# connects; a key that does not match is refused.
def test_sftp_host_key_is_confirmed_then_pinned(server, ring):  # noqa: F811
    with open(server["known"]) as known:
        pinned = known.read().split(" ", 1)[1].strip()
    with open(server["key"]) as key:
        private_key = key.read()
    form, creds = saved.parse("sftp", {"host": "127.0.0.1", "port": server["port"],
                                       "username": "scanner", "root": "/hr"},
                              {"private_key": private_key})
    shown = saved.test_draft("sftp", form, creds, SETTINGS, ring)
    assert shown["code"] == "sftp_host_key_unconfirmed" and shown["host_key"] == pinned
    assert shown["fingerprint"].startswith("SHA256:")
    confirmed = {**form, "host_key": shown["host_key"]}
    assert saved.test_draft("sftp", confirmed, creds, SETTINGS, ring) == {
        "ok": True, "assets": 1, "more": False, "code": None}
    import paramiko

    other = f"ssh-rsa {paramiko.RSAKey.generate(2048).get_base64()}"  # not the server's
    refused = saved.test_draft("sftp", {**form, "host_key": other}, creds, SETTINGS, ring)
    assert refused["ok"] is False and refused["code"].startswith("sftp_host_key")
