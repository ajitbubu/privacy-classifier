"""Sources added in the web UI with their credentials (web W24): the forms, URLs built on the
server, credentials encrypted and write-only, a change of where they go needing them again,
the host allowlist, in-memory secrets, Test Connection, the API's roles and events, and the
worker running a saved source. Connectors are faked here; tests/integration/
test_saved_sources_servers.py runs against real servers. Invented values only."""

import json
import os
import time

import pytest
import sqlalchemy as sa
from test_folder_sources import KEYS, _client, as_, share  # noqa: F401  (fixture)

from pii_app.audit.keys import KeyConfigError, KeyRing, SourceKey, load_source_key
from pii_app.connectors import hubspot
from pii_app.connectors.base import AssetRef, SourceError, read_secret, secrets_in_memory
from pii_app.jobs import saved
from pii_app.jobs.jobs import Job, RunnerConfig
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

KEY = SourceKey(bytes(range(32)))
PASSWORD = "pw-Not-Real/with:odd@chars"
SQL = {"engine": "postgresql", "host": "db.internal", "port": 5432, "database": "crm",
       "username": "scanner"}
SETTINGS = Settings(provider="none", ocr=False)
KEYRING = KeyRing("k1", {"k1": b"k" * 32})
CONFIG = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)


# --- forms -------------------------------------------------------------------------------

# web W24: every connector has a form; secrets are only ever credentials, never shown back.
def test_every_kind_has_a_form_and_secrets_are_credentials_only():
    kinds = {k["kind"]: k for k in saved.form_schema()["kinds"]}
    assert set(kinds) == {"fs", "sql", "mongodb", "s3", "sftp", "sharepoint", "salesforce",
                          "gdrive", "db2i", "onedrive", "m365mail", "spserver", "hubspot",
                          "outreach", "slack", "highspot", "firebase", "s4hana", "successfactors", "sap_rfc"}
    for kind in kinds.values():
        assert all(f["type"] != "secret" for f in kind["fields"])
        assert all(f["type"] == "secret" and f["default"] is None for f in kind["credentials"])
    sql = {f["name"]: f for f in kinds["sql"]["fields"]}
    assert sql["engine"]["options"] == ["postgresql", "mysql", "mariadb", "oracle", "mssql",
                                        "hana"]  # never sqlite; gap T104: hana
    assert sql["host"]["host"] and sql["host"]["bound"] and not sql["database"]["bound"]
    assert [f["name"] for f in kinds["sql"]["fields"]][-1] == "exclude"  # reading options last


# web W24: separate fields; a URL, a path, an option or an unknown field is refused.
@pytest.mark.parametrize("change", [
    {"host": "db.internal/other"}, {"host": "user@db.internal"}, {"host": "db.internal:5432"},
    {"engine": "sqlite"}, {"database": "crm?sslmode=disable"}, {"url": "postgresql://x"},
    {"tls": "maybe"},
])
def test_a_sql_form_refuses_anything_but_its_fields(change):
    with pytest.raises(saved.SavedSourceError) as error:
        saved.parse("sql", {**SQL, **change}, {"password": PASSWORD})
    assert error.value.code == "source_settings_invalid"
    assert PASSWORD not in str(error.value)


def test_credentials_are_checked_and_never_echoed():
    for kind, bad in [("sql", {}), ("sql", {"password": PASSWORD, "extra": "x"}),
                      ("sftp", {}), ("fs", {"password": PASSWORD})]:
        settings = {"fs": {"root": "/srv"}, "sftp": {"host": "h", "username": "u"}}.get(kind, SQL)
        with pytest.raises(saved.SavedSourceError) as error:
            saved.parse(kind, settings, bad)
        assert error.value.code == "source_credentials_invalid"
        assert PASSWORD not in repr(error.value)
    with pytest.raises(saved.SavedSourceError, match="source_kind_unknown"):
        saved.parse("bogus", {}, None)


# web W24: the URL is built here, quoted, with TLS options from the form only.
@pytest.mark.parametrize("engine, tls, expect", [
    ("postgresql", "verify", {"sslmode": "verify-full", "sslrootcert": "system"}),
    ("postgresql", "require", {"sslmode": "require"}),
    ("postgresql", "off", {"sslmode": "disable"}),
    ("mysql", "require", {"ssl_check_hostname": "false"}),
    ("mariadb", "off", {"ssl_disabled": "true"}),
])
def test_the_sql_url_is_built_on_the_server(engine, tls, expect):
    form, creds = saved.parse("sql", {**SQL, "engine": engine, "tls": tls}, {"password": PASSWORD})
    url = sa.engine.make_url(saved.sql_url(form, creds["password"]))
    assert url.password == PASSWORD and url.host == "db.internal" and url.database == "crm"
    assert url.drivername == {"postgresql": "postgresql+psycopg"}.get(engine, f"{engine}+pymysql")
    assert {k: v for k, v in url.query.items() if k != "connect_timeout"} == expect


# gap T61: on Oracle the database name is the service name; TLS is tcps, and "require" turns off
# only the check of the server's name (python-oracledb still checks the certificate's authority).
@pytest.mark.parametrize("tls, protocol, match", [
    ("verify", "tcps", "true"), ("require", "tcps", "false"), ("off", "tcp", "false")])
def test_the_oracle_url_is_built_on_the_server(tls, protocol, match):
    from pii_app.connectors.sql import oracle_dsn

    form, creds = saved.parse("sql", {**SQL, "engine": "oracle", "port": None, "tls": tls},
                              {"password": PASSWORD})
    url = sa.engine.make_url(saved.sql_url(form, creds["password"]))
    assert url.drivername == "oracle+oracledb" and url.password == PASSWORD
    assert url.database is None and dict(url.query) == {
        "service_name": "crm", "protocol": protocol, "ssl_server_dn_match": match}
    pytest.importorskip("oracledb")
    assert f"(PROTOCOL={protocol})(HOST=db.internal)(PORT=1521)" in oracle_dsn(url)


# gap T62: SQL Server's TLS is the connector's own `encrypt` (verify checks the certificate).
@pytest.mark.parametrize("tls", ["verify", "require", "off"])
def test_the_sql_server_url_is_built_on_the_server(tls):
    form, creds = saved.parse("sql", {**SQL, "engine": "mssql", "port": 1433, "tls": tls},
                              {"password": PASSWORD})
    url = sa.engine.make_url(saved.sql_url(form, creds["password"]))
    assert url.drivername == "mssql+pymssql" and url.password == PASSWORD
    assert url.database == "crm" and dict(url.query) == {"encrypt": tls}


def test_mysql_verify_checks_the_certificate_and_host(monkeypatch, tmp_path):
    bundle = tmp_path / "ca.pem"
    bundle.write_text("-----BEGIN CERTIFICATE-----\n")
    monkeypatch.setattr(saved, "_system_ca", lambda: str(bundle))
    form, _ = saved.parse("sql", {**SQL, "engine": "mysql"}, None)
    query = sa.engine.make_url(saved.sql_url(form, PASSWORD)).query
    assert query == {"ssl_ca": str(bundle), "ssl_check_hostname": "true"}


def test_the_mongodb_url_is_built_on_the_server():
    form, _ = saved.parse("mongodb", {"host": "m1.internal", "port": 27017, "username": "a@b",
                                      "replica_set": "rs0"}, None)
    assert saved.mongo_url(form, "p:w/@") == (
        "mongodb://a%40b:p%3Aw%2F%40@m1.internal:27017/?authSource=admin&replicaSet=rs0&tls=true")
    srv, _ = saved.parse("mongodb", {"scheme": "mongodb+srv", "host": "c.example.net",
                                     "port": 27017, "username": "u", "tls": "off"}, None)
    assert saved.mongo_url(srv, "p") == "mongodb+srv://u:p@c.example.net/?authSource=admin&tls=false"


# web W47: the connection choice names its scheme, and the fields say what mongodb+srv:// needs
def test_the_mongodb_form_says_which_choice_is_an_atlas_cluster_name():
    form = next(k for k in saved.form_schema()["kinds"] if k["kind"] == "mongodb")
    fields = {f["name"]: f for f in form["fields"]}
    assert fields["scheme"]["option_labels"] == {
        "mongodb": "Host and port (mongodb://)",
        "mongodb+srv": "Atlas cluster or SRV name (mongodb+srv://)"}
    assert "mongodb+srv://" in fields["host"]["hint"] and "mongodb.net" in fields["host"]["hint"]
    assert "Not used with mongodb+srv://" in fields["port"]["hint"]
    assert "mongodb+srv://" in fields["replica_set"]["hint"]
    atlas, _ = saved.parse("mongodb", {"scheme": "mongodb+srv", "host": "cluster0.abcde.mongodb.net",
                                       "username": "scanner"}, None)
    assert saved.mongo_url(atlas, "p") == (
        "mongodb+srv://scanner:p@cluster0.abcde.mongodb.net/?authSource=admin&tls=true")


# gap T60: a OneDrive source names one user; the secret is only the client secret.
def test_a_onedrive_source_names_one_user():
    form, credentials = saved.parse("onedrive", {"tenant_id": "contoso.onmicrosoft.com",
                                                 "client_id": "c-1", "user": "alex@contoso.com"},
                                    {"client_secret": "s3cret"})
    source, secrets = saved._source("onedrive", form, credentials)
    assert source == {"kind": "onedrive", "tenant_id": "contoso.onmicrosoft.com",
                      "client_id": "c-1", "user": "alex@contoso.com", "folder": "",
                      "include": ["**"], "exclude": []}
    assert secrets == {"client_secret_secret": "s3cret"}
    with pytest.raises(saved.SavedSourceError):
        saved.parse("onedrive", {"tenant_id": "t", "client_id": "c", "user": "a/../b"}, None)


# gap T54b: a Salesforce source can scan Files too; off unless chosen.
def test_a_salesforce_source_can_scan_files_too():
    fields = {"login_url": "https://acme.my.salesforce.com", "client_id": "k"}
    form, credentials = saved.parse("salesforce", fields, {"client_secret": "s3cret"})
    assert saved._source("salesforce", form, credentials)[0]["files"] is False
    form, credentials = saved.parse("salesforce", {**fields, "files": True}, {"client_secret": "s3cret"})
    source, _ = saved._source("salesforce", form, credentials)
    assert source["files"] is True
    assert Job.model_validate({"version": 1, "name": "org", "source": {
        **source, "client_secret_secret": "/run/secrets/x"}}).source.files is True


# gap T97: a HubSpot source is its reading options and the access token; with no objects
# chosen, the connector's default selection applies; no field says where it connects.
def test_a_hubspot_source_is_a_token_and_reading_options():
    form, credentials = saved.parse("hubspot", {"mode": "full"}, {"access_token": "pat-x"})
    source, secrets = saved._source("hubspot", form, credentials)
    assert source == {"kind": "hubspot", "exclude": [], "mode": "full", "sample_rows": 1000}
    assert secrets == {"access_token_secret": "pat-x"}
    job = Job.model_validate({"version": 1, "name": "crm", "source": {
        **source, "access_token_secret": "/run/secrets/x"}})
    assert job.source.include == hubspot.DEFAULT_INCLUDE
    form, credentials = saved.parse("hubspot", {"include": ["contacts"]}, {"access_token": "pat-x"})
    assert saved._source("hubspot", form, credentials)[0]["include"] == ["contacts"]
    assert saved.bound_fields("hubspot") == set()
    assert [m.id for m in saved.METHODS["hubspot"]] == ["private_app"]
    with pytest.raises(saved.SavedSourceError):
        saved.parse("hubspot", {"api_url": "https://evil.example"}, {"access_token": "pat-x"})


# --- credentials -------------------------------------------------------------------------

# web W24: AES-GCM under the source key, bound to the source's name and kind.
def test_credentials_are_sealed_for_one_source():
    blob = saved.seal(KEY, "crm", "sql", {"password": PASSWORD})
    assert PASSWORD.encode() not in blob and saved.unseal(KEY, "crm", "sql", blob) == {
        "password": PASSWORD}
    for name, kind, key in [("other", "sql", KEY), ("crm", "mongodb", KEY),
                            ("crm", "sql", SourceKey(b"\x01" * 32))]:
        with pytest.raises(saved.SavedSourceError, match="source_credentials_unreadable"):
            saved.unseal(key, name, kind, blob)
    with pytest.raises(saved.SavedSourceError, match="source_key_not_configured"):
        saved.seal(None, "crm", "sql", {"password": PASSWORD})
    assert saved.seal(KEY, "crm", "sql", {"password": PASSWORD}) != blob  # a new nonce


def test_the_source_key_is_its_own_file(tmp_path):
    assert load_source_key(None) is None
    path = tmp_path / "source.key"
    path.write_bytes(bytes(range(32)))
    path.chmod(0o600)
    key = load_source_key(str(path))
    assert key == bytes(range(32)) and "00010203" not in repr(key) + str(key)
    path.chmod(0o644)
    with pytest.raises(KeyConfigError, match="source_key_insecure"):
        load_source_key(str(path))


# web W24: changing where credentials go needs them again; anything else does not.
def test_a_change_of_destination_needs_the_credentials_again():
    before, _ = saved.parse("sql", SQL, None)
    for change in ({"host": "evil.example"}, {"port": 6543}, {"username": "root"},
                   {"tls": "off"}, {"engine": "mysql"}):
        after, _ = saved.parse("sql", {**SQL, **change}, None)
        with pytest.raises(saved.SavedSourceError, match="source_credentials_required"):
            saved.check_change("sql", before, after, new_credentials=False)
        saved.check_change("sql", before, after, new_credentials=True)
    after, _ = saved.parse("sql", {**SQL, "database": "hr", "mode": "full"}, None)
    saved.check_change("sql", before, after, new_credentials=False)
    assert saved.bound_fields("sftp") == {"host", "port", "username", "host_key"}
    assert saved.bound_fields("salesforce") == {"login_url", "client_id"}


# web W24: PII_SOURCE_HOSTS limits the hosts a form names (URLs by their host): names by
# name pattern, IP literals by range only.
def test_the_host_allowlist(monkeypatch):
    monkeypatch.setattr(saved.socket, "getaddrinfo", _resolves({}))
    allowed = ("*.internal", "10.0.4.0/24", "acme.my.salesforce.com")
    saved.check_hosts("sql", {"host": "db.internal"}, allowed)
    saved.check_hosts("sql", {"host": "10.0.4.7"}, allowed)
    saved.check_hosts("salesforce", {"login_url": "https://ACME.my.salesforce.com"}, allowed)
    for kind, settings in [("sql", {"host": "db.example.com"}), ("sql", {"host": "10.0.5.1"}),
                           ("s3", {"endpoint_url": "https://minio.example.com"}),
                           ("salesforce", {"login_url": "https://evil.my.salesforce.com"})]:
        with pytest.raises(saved.SavedSourceError, match="source_host_not_allowed"):
            saved.check_hosts(kind, settings, allowed)
    saved.check_hosts("sql", {"host": "anything.example"}, ())  # unset: any host


def _resolves(table):
    def getaddrinfo(host, port, *args, **kwargs):
        if host not in table:
            raise OSError("not resolved")
        return [(2, 1, 6, "", (address, 0)) for address in table[host]]
    return getaddrinfo


# Regression (/cso of W24, finding 35ef6d84): an IP-style pattern matched a DNS name such as
# 10.0.4.db.attacker.example, which resolves wherever its owner says. Now a name that matches no
# name pattern is allowed only when every address it resolves to is inside an IP range.
def test_a_name_that_looks_like_an_allowed_ip_is_checked_by_its_addresses(monkeypatch):
    allowed = ("10.0.4.0/24",)
    monkeypatch.setattr(saved.socket, "getaddrinfo", _resolves({
        "10.0.4.db.attacker.example": ["10.0.9.20"], "db1.corp": ["10.0.4.20"],
        "split.corp": ["10.0.4.21", "169.254.169.254"], "mapped.corp": ["::ffff:10.0.4.22"]}))
    for host in ("10.0.4.db.attacker.example", "split.corp", "nowhere.corp"):
        assert not saved.host_allowed(host, allowed), host
    assert saved.host_allowed("db1.corp", allowed) and saved.host_allowed("mapped.corp", allowed)
    with pytest.raises(saved.SavedSourceError, match="source_host_not_allowed"):
        saved.check_hosts("sql", {"host": "10.0.4.db.attacker.example"}, allowed)


# /cso of W24: a name pattern never matches an IP literal; IP literals are checked by range.
def test_name_patterns_never_match_an_ip(monkeypatch):
    monkeypatch.setattr(saved.socket, "getaddrinfo", _resolves({}))
    assert not saved.host_allowed("10.0.4.7", ("*",))
    assert not saved.host_allowed("10.0.4.7", ("10.*.corp",))
    assert saved.host_allowed("anything.example", ("*",))
    assert saved.host_allowed("fd00::5", ("fd00::/8",)) and not saved.host_allowed("fe80::1", ("fd00::/8",))


# /cso of W24: an IP written as a wildcard is refused when the server starts, with the fix.
def test_ip_wildcards_are_refused_when_the_server_starts(monkeypatch):
    from pii_app.settings import load_settings, source_hosts

    assert source_hosts(" db.internal, *.Corp.Example ,10.0.4.0/24, 10.0.4.7, *") == (
        "db.internal", "*.corp.example", "10.0.4.0/24", "10.0.4.7/32", "*")
    for bad in ("10.0.4.*", "10.*", "db internal", "http://db.internal"):
        with pytest.raises(ValueError, match="PII_SOURCE_HOSTS"):
            source_hosts(bad)
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setenv("PII_SOURCE_HOSTS", "db.internal,10.0.4.*")
    with pytest.raises(ValueError, match="CIDR"):
        load_settings()


# --- in-memory secrets ---------------------------------------------------------------------

# web W24: a reference resolves only while held, and never falls back to a file of its name.
def test_a_memory_secret_lives_only_for_its_block(tmp_path, monkeypatch):
    with secrets_in_memory({"url": "postgresql://u:p@h/d"}) as refs:
        ref = refs["url"]
        assert read_secret(ref, "code") == "postgresql://u:p@h/d"
        monkeypatch.chdir(tmp_path)
        (tmp_path / ref).write_text("from a file")
    with pytest.raises(SourceError) as error:
        read_secret(ref, "sql_url_secret_unreadable")
    assert error.value.code == "sql_url_secret_unreadable"


# --- Test Connection ----------------------------------------------------------------------

class FakeConnector:
    """Remembers what its secret reference held while it was being used."""

    seen: list[str] = []

    def __init__(self, job, fail=None, items=3):
        self.job, self.fail, self.items, self.closed = job, fail, items, False

    def list_assets(self):
        FakeConnector.seen.append(read_secret(self.job.source.url_secret, "sql_url_secret_unreadable"))
        if self.fail:
            raise self.fail
        for n in range(self.items):
            yield AssetRef(locator=f"t{n}", filename=f"t{n}.sqltable", digest="d", metadata={})

    def probe(self, ref):
        pass

    def read(self, ref):
        raise AssertionError("probe is used")

    def close(self):
        self.closed = True


def _fake(monkeypatch, **kw):
    made = []

    def build(job, keyring=None):
        made.append(FakeConnector(job, **kw))
        return made[-1]

    FakeConnector.seen = []
    monkeypatch.setattr(saved, "build_connector", build)
    return made


def test_test_connection_counts_and_reads_one_item(monkeypatch):
    made = _fake(monkeypatch)
    form, creds = saved.parse("sql", SQL, {"password": PASSWORD})
    result = saved.test_draft("sql", form, creds, SETTINGS, None)
    assert result == {"ok": True, "assets": 3, "more": False, "code": None}
    assert sa.engine.make_url(FakeConnector.seen[0]).password == PASSWORD and made[0].closed
    assert made[0].job.source.url_secret.startswith("memory:")
    with pytest.raises(SourceError):  # gone once the test is over
        read_secret(made[0].job.source.url_secret, "x")
    monkeypatch.setattr(saved, "TEST_LIST_LIMIT", 2)
    assert saved.test_draft("sql", form, creds, SETTINGS, None)["more"] is True


def test_a_failed_test_gives_a_code_never_the_message(monkeypatch):
    form, creds = saved.parse("sql", SQL, {"password": PASSWORD})
    _fake(monkeypatch, fail=SourceError("sql_connect_failed"))
    assert saved.test_draft("sql", form, creds, SETTINGS, None) == {
        "ok": False, "code": "sql_connect_failed"}
    _fake(monkeypatch, fail=RuntimeError(f"could not connect with {PASSWORD}"))
    result = saved.test_draft("sql", form, creds, SETTINGS, None)
    assert result == {"ok": False, "code": "source_test_failed"}
    limited = Settings(provider="none", ocr=False, source_hosts=("*.corp.example",))
    monkeypatch.setattr(saved.socket, "getaddrinfo", _resolves({}))
    with pytest.raises(saved.SavedSourceError, match="source_host_not_allowed"):
        saved.test_draft("sql", form, creds, limited, None)


# web W24: an SFTP host key is shown to confirm, never trusted on first use.
def test_an_unconfirmed_sftp_host_key_is_shown_not_trusted(monkeypatch):
    monkeypatch.setattr(saved, "sftp_host_key",
                        lambda host, port: ("ssh-ed25519 AAAAC3Nza", "SHA256:abc"))
    made = _fake(monkeypatch)
    form, creds = saved.parse("sftp", {"host": "files.internal", "username": "u"},
                              {"password": PASSWORD})
    assert saved.test_draft("sftp", form, creds, SETTINGS, None) == {
        "ok": False, "code": "sftp_host_key_unconfirmed", "host_key": "ssh-ed25519 AAAAC3Nza",
        "fingerprint": "SHA256:abc"}
    assert made == []  # nothing was sent but the handshake


# --- the API ---------------------------------------------------------------------------------

def _source_client(monkeypatch, tmp_path, key=True, hosts=None):
    if key:
        path = tmp_path / "source.key"
        path.write_bytes(bytes(range(32)))
        path.chmod(0o600)
        monkeypatch.setenv("PII_SOURCE_KEY_FILE", str(path))
    else:
        monkeypatch.delenv("PII_SOURCE_KEY_FILE", raising=False)
    if hosts is None:
        monkeypatch.delenv("PII_SOURCE_HOSTS", raising=False)
    else:
        monkeypatch.setenv("PII_SOURCE_HOSTS", hosts)
    return _client(monkeypatch, tmp_path)


def _body(**kw):
    return {"name": "crm-db", "kind": "sql", "settings": SQL,
            "credentials": {"password": PASSWORD}, "interval_minutes": 1440, **kw}


# web W24: an admin saves a source with its credentials; they are never returned, stored
# only encrypted, and every action is an event without a value.
def test_an_admin_saves_a_source_and_its_credentials_stay_hidden(monkeypatch, tmp_path):
    _fake(monkeypatch)
    with _source_client(monkeypatch, tmp_path) as client:
        forms = client.get("/v1/source-forms", headers=as_("admin")).json()
        assert forms["key_configured"] is True and forms["hosts_limited"] is False
        tested = client.post("/v1/source-tests", headers=as_("admin"),
                             json={"kind": "sql", "settings": SQL,
                                   "credentials": {"password": PASSWORD}})
        assert tested.json() == {"ok": True, "assets": 3, "more": False, "code": None}
        created = client.post("/v1/saved-sources", headers=as_("admin"), json=_body())
        assert created.status_code == 201, created.text
        listed = client.get("/v1/saved-sources", headers=as_("admin")).json()["saved_sources"]
        [view] = listed
        assert view["credentials"]["set"] is True and view["credentials"]["set_by"] == "admin-person"
        assert view["settings"]["host"] == "db.internal"
        text = created.text + json.dumps(listed)
        assert PASSWORD not in text and "password" not in json.dumps(view["settings"])
        retest = client.post("/v1/saved-sources/crm-db/test", headers=as_("admin"), json={})
        assert retest.json()["ok"] is True
        assert sa.engine.make_url(FakeConnector.seen[-1]).password == PASSWORD
        events = client.get("/v1/saved-sources/crm-db/events", headers=as_("admin")).json()["events"]
        assert [e["action"] for e in events][::-1] == ["created", "tested"]
        assert PASSWORD not in json.dumps(events)
        engine = sa.create_engine(os.environ["PII_STORE_URL"])
        with engine.connect() as conn:
            raw = json.dumps([list(map(str, row)) for row in conn.execute(
                sa.select(store_mod.folder_sources, store_mod.source_events.c.outcome)
                .select_from(store_mod.folder_sources.outerjoin(
                    store_mod.source_events, sa.true())))])
        engine.dispose()
        assert PASSWORD not in raw  # stored encrypted only
        assert client.delete("/v1/saved-sources/crm-db", headers=as_("admin")).status_code == 204
        assert client.get("/v1/saved-sources", headers=as_("admin")).json()["saved_sources"] == []


# web W24: a stored password never goes to a new host, by a change or by a test.
def test_a_new_destination_needs_the_credentials_again(monkeypatch, tmp_path):
    _fake(monkeypatch)
    with _source_client(monkeypatch, tmp_path) as client:
        client.post("/v1/saved-sources", headers=as_("admin"), json=_body())
        moved = {**SQL, "host": "evil.example"}
        change = client.put("/v1/saved-sources/crm-db", headers=as_("admin"),
                            json={"settings": moved})
        assert (change.status_code, change.json()["detail"]) == (422, "source_credentials_required")
        FakeConnector.seen = []
        test = client.post("/v1/saved-sources/crm-db/test", headers=as_("admin"),
                           json={"settings": moved})
        assert test.json() == {"ok": False, "code": "source_credentials_required"}
        assert FakeConnector.seen == []
        same_place = client.put("/v1/saved-sources/crm-db", headers=as_("admin"),
                                json={"settings": {**SQL, "database": "hr"}})
        assert same_place.status_code == 200 and same_place.json()["credentials"]["set"] is True
        new = client.put("/v1/saved-sources/crm-db", headers=as_("admin"),
                         json={"settings": moved, "credentials": {"password": "other-pw"}})
        assert new.status_code == 200 and new.json()["settings"]["host"] == "evil.example"
        events = client.get("/v1/saved-sources/crm-db/events", headers=as_("admin")).json()
        assert "credentials_set" in [e["action"] for e in events["events"]]


@pytest.mark.parametrize("body, status, code", [
    (_body(credentials=None), 422, "source_credentials_missing"),
    (_body(kind="nosuch"), 422, "source_kind_unknown"),
    (_body(settings={**SQL, "host": "db.example.com"}), 422, "source_host_not_allowed"),
    (_body(kind="sftp", settings={"host": "files.internal", "username": "u"}), 422,
     "sftp_host_key_unconfirmed"),
])
def test_refused_sources_have_their_code(monkeypatch, tmp_path, body, status, code):
    with _source_client(monkeypatch, tmp_path, hosts="*.internal") as client:
        reply = client.post("/v1/saved-sources", headers=as_("admin"), json=body)
        assert (reply.status_code, reply.json()["detail"]) == (status, code)
        assert client.get("/v1/saved-sources", headers=as_("admin")).json()["saved_sources"] == []


def test_without_the_source_key_credentials_are_refused(monkeypatch, tmp_path):
    with _source_client(monkeypatch, tmp_path, key=False) as client:
        assert client.get("/v1/source-forms", headers=as_("admin")).json()["key_configured"] is False
        reply = client.post("/v1/saved-sources", headers=as_("admin"), json=_body())
        assert (reply.status_code, reply.json()["detail"]) == (503, "source_key_not_configured")


# web W24: admins only; writes need the UI's CSRF header; names stay unique across kinds.
def test_only_an_admin_manages_saved_sources(monkeypatch, tmp_path, share):  # noqa: F811
    with _source_client(monkeypatch, tmp_path) as client:
        for role in ("viewer", "reviewer"):
            for method, path, body in [
                ("get", "/v1/source-forms", None), ("get", "/v1/saved-sources", None),
                ("post", "/v1/saved-sources", _body()), ("post", "/v1/source-tests",
                                                          {"kind": "sql", "settings": SQL}),
                ("put", "/v1/saved-sources/crm-db", {"settings": SQL}),
                ("post", "/v1/saved-sources/crm-db/test", {}),
                ("post", "/v1/saved-sources/crm-db/scan", None),
                ("delete", "/v1/saved-sources/crm-db", None),
                ("post", "/v1/sources/crm-db/revoke", None),
                ("get", "/v1/saved-sources/crm-db/events", None)]:
                kwargs = {"headers": as_(role)} | ({"json": body} if body is not None else {})
                assert getattr(client, method)(path, **kwargs).status_code == 403, (role, path)
        bare = client.post("/v1/saved-sources", json=_body(), headers={"X-API-Key": KEYS["admin"]})
        assert (bare.status_code, bare.json()["detail"]) == (403, "csrf_header_required")
        folder = client.post("/v1/saved-sources", headers=as_("admin"), json={
            "name": "crm-db", "kind": "fs", "settings": {"root": str(share)}})
        assert folder.status_code == 201 and folder.json()["settings"]["root"] == str(share)
        taken = client.post("/v1/saved-sources", headers=as_("admin"), json=_body())
        assert (taken.status_code, taken.json()["detail"]) == (409, "source_name_taken")
        assert client.post("/v1/saved-sources/nope/scan", headers=as_("admin")).status_code == 404


# --- the worker ------------------------------------------------------------------------------

def _store(tmp_path):
    store_url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(store_url)
    return Store(store_url)


# web W24: the worker runs a saved source with its credentials held in memory for the run.
def test_the_worker_runs_a_saved_source_with_memory_credentials(tmp_path, monkeypatch):
    store = _store(tmp_path)
    form, creds = saved.parse("sql", SQL, {"password": PASSWORD})
    store.add_saved_source("crm-db", "sql", None, "alex", True, settings=form,
                           credentials=saved.seal(KEY, "crm-db", "sql", creds))
    seen = []

    def run_job(job, **kw):
        seen.append((job.name, read_secret(job.source.url_secret, "x")))

    monkeypatch.setattr(saved, "run_job", run_job)
    scans = saved.SavedScans(store, Pipeline(), KEYRING, SETTINGS, lambda: None,
                             config=CONFIG, source_key=KEY)
    assert scans.run_once() is True
    [(name, url)] = seen
    assert name == "crm-db" and sa.engine.make_url(url).password == PASSWORD
    assert scans.run_once() is False  # claimed once
    store.close()


@pytest.mark.parametrize("key, settings, code", [
    (None, SETTINGS, "source_key_not_configured"),
    (SourceKey(b"\x02" * 32), SETTINGS, "source_credentials_unreadable"),
    (KEY, Settings(provider="none", ocr=False, source_hosts=("*.corp.example",)),
     "source_host_not_allowed"),
])
def test_a_saved_source_the_worker_cannot_run_is_an_event(tmp_path, monkeypatch, key, settings,
                                                          code):
    store = _store(tmp_path)
    form, creds = saved.parse("sql", SQL, {"password": PASSWORD})
    store.add_saved_source("crm-db", "sql", None, "alex", True, settings=form,
                           credentials=saved.seal(KEY, "crm-db", "sql", creds))
    ran = []
    monkeypatch.setattr(saved, "run_job", lambda *a, **k: ran.append(1))
    assert saved.SavedScans(store, Pipeline(), KEYRING, settings, lambda: None, config=CONFIG,
                            source_key=key).run_once() is True
    assert ran == []
    [event] = [e for e in store.source_events("crm-db") if e["action"] == "run_refused"]
    assert (event["outcome"], event["actor"]) == (code, "worker")
    store.close()


def test_saved_sources_never_list_credentials_and_folders_stay_folders(tmp_path):
    store = _store(tmp_path)
    store.add_folder_source("share", "/srv/share", None, "alex", scan_now=False)
    store.add_saved_source("crm-db", "sql", 60, "alex", False, settings={"host": "h"},
                           credentials=b"\x01sealed")
    assert [r["name"] for r in store.folder_sources()] == ["share"]
    rows = {r["name"]: r for r in store.saved_sources()}
    assert "credentials" not in rows["crm-db"] and rows["crm-db"]["credentials_set"] is True
    assert rows["share"]["credentials_set"] is False
    assert store.saved_source("crm-db")["credentials"] == b"\x01sealed"
    before = time.time()
    assert store.update_saved_source("crm-db", settings={"host": "h"}, interval_minutes=None,
                                     actor="sam", credentials=b"\x01new")
    row = store.saved_source("crm-db")
    assert row["credentials"] == b"\x01new" and row["credentials_set_by"] == "sam"
    assert row["credentials_set_ms"] >= int(before * 1000) - 1000
    assert not store.update_saved_source("nope", settings={}, interval_minutes=None, actor="x")
    store.close()


# --- sign-in methods (web W43a) -----------------------------------------------------------

# web W43a: every connector names how it signs in; each method's fields and secrets are the
# form's own, its fields are shown under it, and what to scan is its own section.
def test_every_kind_names_its_sign_in_methods():
    for kind in saved.form_schema()["kinds"]:
        fields = {f["name"]: f for f in kind["fields"]}
        secrets = {f["name"] for f in kind["credentials"]}
        assert kind["methods"], kind["kind"]
        for method in kind["methods"]:
            assert method["label"] and method["setup"]
            assert all(fields[name]["section"] == "auth" for name in method["fields"])
            assert set(method["credentials"]) <= secrets
        assert {f["section"] for f in kind["fields"]} <= {"auth", "connection", "scan"}
    kinds = {k["kind"]: k for k in saved.form_schema()["kinds"]}
    assert [m["id"] for m in kinds["sftp"]["methods"]] == ["ssh_key", "password"]
    assert [m["id"] for m in kinds["s3"]["methods"]] == ["access_key", "server_role"]
    sql = {f["name"]: f for f in kinds["sql"]["fields"]}
    assert sql["engine"]["option_labels"]["postgresql"] == "PostgreSQL"
    assert sql["tls"]["option_labels"]["off"].startswith("Not encrypted")
    assert sql["mode"]["section"] == "scan" and sql["host"]["section"] == "connection"
    assert sql["username"]["section"] == "auth"


@pytest.mark.parametrize("kind, settings, credentials", [
    ("sftp", {"host": "files.internal", "username": "u", "auth_method": "ssh_key"}, {"password": "p"}),
    ("sftp", {"host": "files.internal", "username": "u", "auth_method": "password"},
     {"password": "p", "private_key": "k"}),
    ("s3", {"bucket": "scans-1", "auth_method": "server_role"},
     {"access_key_id": "A" * 20, "secret_access_key": "s" * 40}),
    ("gdrive", {"auth_method": "delegation"}, {"service_account_json": "{}"}),
])
def test_credentials_and_fields_must_be_the_methods(kind, settings, credentials):
    with pytest.raises(saved.SavedSourceError) as error:
        saved.parse(kind, settings, credentials)
    assert error.value.code in ("source_credentials_invalid", "source_settings_invalid")


def test_a_method_keeps_only_its_own_fields_and_secrets():
    form, creds = saved.parse("gdrive", {"subject": "alex@example.com", "auth_method": "service_account"},
                              {"service_account_json": "{}"})
    assert form["subject"] is None and form["auth_method"] == "service_account"
    form, _ = saved.parse("s3", {"bucket": "scans-1", "auth_method": "server_role"}, None)
    source, secrets = saved._source("s3", form, {"access_key_id": "A" * 20})  # stored earlier
    assert secrets == {} and source["bucket"] == "scans-1"
    with pytest.raises(saved.SavedSourceError) as error:
        saved.parse("sftp", {"host": "h.internal", "username": "u", "auth_method": "kerberos"}, None)
    assert error.value.code == "source_auth_method_unknown"


# web W43a: a source saved before W43 keeps working; its method is the one its settings imply.
def test_a_source_saved_before_methods_keeps_its_settings():
    assert saved.method_of("gdrive", {"subject": "alex@example.com"}).id == "delegation"
    assert saved.method_of("gdrive", {"folder_id": "root"}).id == "service_account"
    assert saved.method_of("sftp", {"host": "h"}).id == "ssh_key"
    form, _ = saved.parse("gdrive", {"subject": "alex@example.com"}, None)
    assert form["subject"] == "alex@example.com" and "auth_method" not in form
    source, secrets = saved._source("sftp", {"host": "h", "port": 22, "username": "u", "root": ".",
                                             "host_key": "ssh-ed25519 AAAA", "include": ["**"],
                                             "exclude": []}, {"password": "p"})
    assert secrets["password_secret"] == "p"  # not dropped for want of a method


# web W43a: another way in needs its own credentials, except the server's role, which needs none.
def test_changing_the_method_needs_its_credentials():
    before = {"host": "h", "username": "u", "auth_method": "ssh_key"}
    with pytest.raises(saved.SavedSourceError) as error:
        saved.check_change("sftp", before, {**before, "auth_method": "password"}, False)
    assert error.value.code == "source_credentials_required"
    saved.check_change("sftp", before, {**before, "auth_method": "password"}, True)
    saved.check_change("s3", {"bucket": "b"}, {"bucket": "b", "auth_method": "server_role"}, False)


# --- secret references (web W43b) ----------------------------------------------------------

REFS = Settings(provider="none", ocr=False, secret_ref_prefix="SCANNER_", secret_ref_dir=None)


# web W43b: the prefix is the server's own choice, never PII_ (its own settings and key paths).
@pytest.mark.parametrize("raw, ok", [("SCANNER_", True), ("", True), ("PII_", False),
                                     ("PII_SRC_", False), ("scanner_", False), ("SCANNER", False)])
def test_the_reference_prefix(raw, ok):
    from pii_app.settings import secret_ref_prefix

    if ok:
        assert secret_ref_prefix(raw) == (raw or None)
    else:
        with pytest.raises(ValueError):
            secret_ref_prefix(raw)


def test_the_reference_folder_must_exist(monkeypatch, tmp_path):
    from pii_app.settings import load_settings

    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setenv("PII_SECRET_REF_DIR", "relative/dir")
    with pytest.raises(ValueError, match="PII_SECRET_REF_DIR"):
        load_settings()
    monkeypatch.setenv("PII_SECRET_REF_DIR", str(tmp_path))
    assert load_settings().secret_ref_dir == os.path.realpath(tmp_path)


# web W43b: a secret named instead of typed: only the method's, never both, in a fixed shape.
@pytest.mark.parametrize("refs, credentials", [
    ({"password": "env:scanner_pw"}, None),             # lower case
    ({"password": "file:../etc/passwd"}, None),         # a path
    ({"password": "file:a/b"}, None),
    ({"password": "vault:x"}, None),
    ({"private_key": "env:SCANNER_KEY"}, None),         # not the method's secret
    ({"password": "env:SCANNER_PW"}, {"password": "typed-too"}),
])
def test_a_reference_must_be_the_methods_and_well_formed(refs, credentials):
    settings = {"host": "files.internal", "username": "u", "auth_method": "password",
                "secret_refs": refs}
    with pytest.raises(saved.SavedSourceError) as error:
        saved.parse("sftp", settings, credentials)
    assert error.value.code in ("source_settings_invalid", "source_credentials_invalid")


def test_a_referenced_secret_is_kept_as_a_name():
    form, values = saved.parse("s3", {"bucket": "scans-1", "auth_method": "access_key",
                                      "secret_refs": {"secret_access_key": "file:s3-secret"}},
                               {"access_key_id": "AKIAEXAMPLE0000000"})
    assert form["secret_refs"] == {"secret_access_key": "file:s3-secret"}
    assert values == {"access_key_id": "AKIAEXAMPLE0000000"}
    with pytest.raises(saved.SavedSourceError):  # the typed one still follows its rules
        saved.parse("s3", {"bucket": "scans-1", "auth_method": "access_key",
                           "secret_refs": {"secret_access_key": "file:s3-secret"}},
                    {"access_key_id": "short"})


# web W43b: only what the server allows: its prefix for variables, its folder for files.
def test_references_outside_the_servers_limits_are_refused():
    with pytest.raises(saved.SavedSourceError, match="source_secret_ref_not_allowed"):
        saved.check_refs({"password": "env:SCANNER_PW"}, SETTINGS)       # none allowed
    with pytest.raises(saved.SavedSourceError, match="source_secret_ref_not_allowed"):
        saved.check_refs({"password": "env:HOME"}, REFS)                 # another prefix
    with pytest.raises(saved.SavedSourceError, match="source_secret_ref_not_allowed"):
        saved.check_refs({"password": "file:pw"}, REFS)                  # no folder
    saved.check_refs({"password": "env:SCANNER_PW"}, REFS)


def test_references_are_read_when_used(monkeypatch, tmp_path):
    folder = tmp_path / "secrets"
    folder.mkdir()
    (folder / "pw").write_text("from-a-file\n")
    (tmp_path / "outside").write_text("not-for-sources")
    (folder / "escape").symlink_to(tmp_path / "outside")
    (folder / "big").write_bytes(b"x" * (saved.SECRET_REF_MAX_BYTES + 1))
    allowed = Settings(provider="none", ocr=False, secret_ref_prefix="SCANNER_",
                       secret_ref_dir=os.path.realpath(folder))
    monkeypatch.setenv("SCANNER_PW", "from-the-env")
    assert saved.resolve_refs({"a": "env:SCANNER_PW", "b": "file:pw"}, allowed) == {
        "a": "from-the-env", "b": "from-a-file"}
    for missing in ("env:SCANNER_NONE", "file:nope", "file:escape", "file:big"):
        with pytest.raises(saved.SavedSourceError, match="source_secret_ref_missing"):
            saved.resolve_refs({"a": missing}, allowed)


# web W43b: a test or a run reads the referenced secret into memory, merged with typed ones.
def test_a_draft_test_uses_the_referenced_secret(monkeypatch):
    made = _fake(monkeypatch)
    monkeypatch.setenv("SCANNER_DB_PW", PASSWORD)
    form, creds = saved.parse("sql", {**SQL, "auth_method": "password",
                                      "secret_refs": {"password": "env:SCANNER_DB_PW"}}, {})
    assert creds == {}
    assert saved.test_draft("sql", form, creds, REFS, None)["ok"] is True
    assert sa.engine.make_url(FakeConnector.seen[-1]).password == PASSWORD and made


# web W43b: with every secret named, nothing stored travels anywhere new: no retyping.
def test_a_wholly_referenced_source_may_change_where_it_connects():
    before = {**SQL, "auth_method": "password", "secret_refs": {"password": "env:SCANNER_PW"}}
    after = {**before, "host": "db2.internal"}
    assert saved.referenced_all("sql", after)
    saved.check_change("sql", before, after, saved.referenced_all("sql", after))
    assert not saved.referenced_all("sql", {**SQL, "auth_method": "password"})


# web W43b: saved with references and no source key (nothing to encrypt); the forms say what
# the server allows; a reference outside it is refused with its code.
def test_the_api_saves_a_source_by_reference(monkeypatch, tmp_path):
    _fake(monkeypatch)
    monkeypatch.setenv("PII_SECRET_REF_PREFIX", "SCANNER_")
    monkeypatch.setenv("SCANNER_DB_PW", PASSWORD)
    settings = {**SQL, "auth_method": "password", "secret_refs": {"password": "env:SCANNER_DB_PW"}}
    with _source_client(monkeypatch, tmp_path, key=False) as client:
        forms = client.get("/v1/source-forms", headers=as_("admin")).json()
        assert forms["secret_refs"] == {"env_prefix": "SCANNER_", "dir": None}
        created = client.post("/v1/saved-sources", headers=as_("admin"),
                              json=_body(settings=settings, credentials=None))
        assert created.status_code == 201, created.text
        view = created.json()
        assert view["credentials"]["set"] is False
        assert view["settings"]["secret_refs"] == {"password": "env:SCANNER_DB_PW"}
        assert PASSWORD not in created.text
        tested = client.post("/v1/saved-sources/crm-db/test", headers=as_("admin"), json={})
        assert tested.json()["ok"] is True
        refused = client.post("/v1/saved-sources", headers=as_("admin"), json=_body(
            name="other", settings={**settings, "secret_refs": {"password": "env:HOME"}},
            credentials=None))
        assert refused.status_code == 422 and refused.json()["detail"] == "source_secret_ref_not_allowed"


# gap T63: Microsoft 365 Mail names its mailboxes; the secret is only the client secret.
def test_a_mail_source_names_its_mailboxes():
    form, creds = saved.parse("m365mail", {"tenant_id": "contoso.onmicrosoft.com", "client_id": "app-1",
                                           "mailboxes": ["hr@contoso.example"], "since_days": 90},
                              {"client_secret": "s3cret"})
    source, secrets = saved._source("m365mail", form, creds)
    assert source == {"kind": "m365mail", "tenant_id": "contoso.onmicrosoft.com", "client_id": "app-1",
                      "mailboxes": ["hr@contoso.example"], "since_days": 90}
    assert secrets == {"client_secret_secret": "s3cret"}
    fields = {f["name"]: f for k in saved.form_schema()["kinds"] if k["kind"] == "m365mail"
              for f in k["fields"]}
    assert fields["mailboxes"]["section"] == "connection" and fields["since_days"]["section"] == "scan"
    for bad in ({"mailboxes": []}, {"mailboxes": ["a b@c"]}, {"since_days": 0}):
        with pytest.raises(saved.SavedSourceError):
            saved.parse("m365mail", {"tenant_id": "t", "client_id": "c",
                                     "mailboxes": ["hr@contoso.example"], **bad}, None)


# --- rotated refresh tokens (web W43d) -----------------------------------------------------

# web W43d: a memory reference takes the provider's new token; a mounted file is never rewritten.
def test_a_rotated_token_is_written_back_to_memory_only(tmp_path):
    from pii_app.connectors.base import memory_secret, replace_secret

    file = tmp_path / "token"
    file.write_text("rt-file")
    assert replace_secret(str(file), "rt-new") is False and file.read_text() == "rt-file"
    with secrets_in_memory({"t": "rt-1"}) as refs:
        assert replace_secret(refs["t"], "rt-2") is True
        assert read_secret(refs["t"], "x") == "rt-2" and memory_secret(refs["t"]) == "rt-2"
    assert replace_secret(refs["t"], "rt-3") is False  # gone once the block ended


# web W43d: the worker keeps the token a run was given in place of the stored one, unless the
# stored credentials changed meanwhile (an admin signed in again): never overwritten.
@pytest.mark.parametrize("signed_in_meanwhile", [False, True])
def test_the_worker_keeps_a_rotated_refresh_token(tmp_path, monkeypatch, signed_in_meanwhile):
    from pii_app.connectors.base import replace_secret

    store = _store(tmp_path)
    form, creds = saved.parse("onedrive", {"tenant_id": "t", "client_id": "c", "user": "a@b.example",
                                           "auth_method": "sign_in"},
                              {"client_secret": "cs", "refresh_token": "rt-1"})
    store.add_saved_source("drive", "onedrive", None, "alex", True, settings=form,
                           credentials=saved.seal(KEY, "drive", "onedrive", creds))

    def run_job(job, **kw):  # the connector refreshed its token and got a new one
        assert read_secret(job.source.refresh_token_secret, "x") == "rt-1"
        replace_secret(job.source.refresh_token_secret, "rt-2")
        if signed_in_meanwhile:
            store.update_saved_source("drive", settings=form, interval_minutes=None, actor="alex",
                                      credentials=saved.seal(KEY, "drive", "onedrive",
                                                             {**creds, "refresh_token": "rt-admin"}))

    monkeypatch.setattr(saved, "run_job", run_job)
    scans = saved.SavedScans(store, Pipeline(), KEYRING, SETTINGS, lambda: None,
                             config=CONFIG, source_key=KEY)
    assert scans.run_once() is True
    kept = saved.unseal(KEY, "drive", "onedrive", store.saved_source("drive")["credentials"])
    assert kept == {"client_secret": "cs", "refresh_token": "rt-admin" if signed_in_meanwhile else "rt-2"}
    events = [e["action"] for e in store.source_events("drive")]
    assert ("credentials_rotated" in events) is (not signed_in_meanwhile)
    store.close()


# web W43d: a test that used a new sign-in gives the new token back to that sign-in.
def test_a_pending_sign_in_takes_its_rotated_token():
    from pii_app.jobs.oauth import SignIns

    sign_ins = SignIns()
    started = sign_ins.start(kind="salesforce", actor="a", base_url="https://acme.my.salesforce.com",
                             client_id="k", client_secret="s", redirect_uri="https://app.example/oauth/callback",
                             scopes=("api",))
    sign_ins._exchange = lambda item, code: ("rt-1", None)  # type: ignore[method-assign]
    sign_ins.finish(state=started["state"], actor="a", code="c")
    sign_ins.rotate(started["state"], actor="a", token="rt-2")
    assert sign_ins.take(started["state"], actor="a", kind="salesforce",
                         base_url="https://acme.my.salesforce.com", client_id="k", use_up=True)[0] == "rt-2"
