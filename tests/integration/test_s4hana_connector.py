"""SAP S/4HANA connector (gap T102) against a local fake of an S/4HANA system's OData v2 APIs: the
Business Partner service's service document, entity sets ($format=json, $top, $skip, server-side
paging by __next) and $count, Basic sign-in and an OAuth 2.0 client credentials token endpoint,
in SAP Gateway's JSON shapes, over invented data. Synthetic data only."""

import base64
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
import sqlalchemy as sa

from pii_app.audit.keys import load_keyring
from pii_app.connectors import odata, s4hana
from pii_app.connectors.base import AssetReadError, SourceError
from pii_app.connectors.s4hana import S4HanaConnector, check_base_url, check_service
from pii_app.jobs import saved
from pii_app.jobs.jobs import Job, RunnerConfig, build_connector, probe_source, run_job
from pii_app.pipeline import Pipeline
from pii_app.schema import ScanError
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

BP = "/sap/opu/odata/sap/API_BUSINESS_PARTNER"
USER, PASSWORD = "SCANNER_COMM", "Fake-Comm-Passw0rd"
CLIENT_ID, CLIENT_SECRET = "scanner-client", "fake-client-secret-1"
TOKEN = "fake-s4-bearer-token"


def _partner(i):
    return {"__metadata": {"id": f"{BP}/A_BusinessPartner('{1000 + i}')", "type": "API_BUSINESS_PARTNER.A_BusinessPartnerType"},
            "BusinessPartner": str(1000 + i), "FirstName": f"Ana{i}", "LastName": "Example",
            "BirthDate": "/Date(631152000000)/", "CreationDate": "/Date(1700000000123)/",
            "SearchTerm1": f"partner{i}.person@example.com",
            "to_BusinessPartnerAddress": {"__deferred": {"uri": f"{BP}/A_BusinessPartner('{1000 + i}')/to_BusinessPartnerAddress"}}}


class System:
    """The fake system: two entity sets with records, an empty one, failure switches."""

    def __init__(self):
        self.sets = {
            "A_BusinessPartner": [_partner(i) for i in range(5)],
            "A_AddressEmailAddress": [
                {"__metadata": {"type": "API_BUSINESS_PARTNER.A_AddressEmailAddressType"},
                 "AddressID": "22", "Person": "9", "EmailAddress": "x.person@example.com",
                 "Validity": {"__metadata": {"type": "API_BUSINESS_PARTNER.Validity"},
                              "ValidFrom": "/Date(1577836800000+0000)/", "Note": "y.person@example.org"},
                 "to_Address": {"__deferred": {"uri": "elsewhere"}}}],
            "A_BusinessPartnerBank": [],
        }
        self.requests: list[tuple[str, str]] = []
        self.auth_headers: list[str | None] = []
        self.token_requests: list[tuple[str | None, bytes]] = []
        self.status_for: dict[str, int] = {}  # path prefix -> status
        self.page_size: int | None = None  # server-side paging with __next
        self.next_base: str | None = None  # a __next on another host
        self.no_count = False
        self.ignore_skip = False
        self.tokens_issued = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, code, data, kind="application/json"):
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _json(self, body, code=200):
                self._send(code, json.dumps(body).encode())

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                outer.requests.append(("POST", self.path))
                outer.token_requests.append((self.headers.get("Authorization"), body))
                client = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
                if urlsplit(self.path).path != "/oauth/token":
                    return self._json({"error": "not_found"}, 404)
                if (self.headers.get("Authorization") != f"Basic {client}"
                        or parse_qs(body.decode()) != {"grant_type": ["client_credentials"]}):
                    return self._json({"error": "invalid_client"}, 401)
                outer.tokens_issued += 1
                return self._json({"access_token": TOKEN, "token_type": "Bearer", "expires_in": 3600})

            def do_GET(self):
                parts = urlsplit(self.path)
                path = unquote(parts.path)
                query = {k: v[0] for k, v in parse_qs(parts.query).items()}
                outer.requests.append(("GET", self.path))
                outer.auth_headers.append(self.headers.get("Authorization"))
                basic = "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
                if self.headers.get("Authorization") not in (basic, f"Bearer {TOKEN}"):
                    return self._json({"error": {"code": "/IWFND/401"}}, 401)
                for prefix, status in outer.status_for.items():
                    if path.startswith(prefix):
                        return self._json({"error": {"code": str(status)}}, status)
                if not path.startswith(BP + "/"):
                    return self._json({"error": {"message": {"value": "No service found"}}}, 404)
                rest = path.removeprefix(BP + "/")
                if rest == "":
                    assert query.get("$format") == "json"
                    return self._json({"d": {"EntitySets": [*outer.sets, "bad name"]}})
                name, _, tail = rest.partition("/")
                if name not in outer.sets:
                    return self._json({"error": {"code": "404"}}, 404)
                records = outer.sets[name]
                if tail == "$count":
                    if outer.no_count:
                        return self._json({"error": {"code": "501"}}, 501)
                    return self._send(200, str(len(records)).encode(), "text/plain")
                assert query.get("$format") == "json"
                start = int(query.get("$skiptoken") or (0 if outer.ignore_skip else query.get("$skip") or 0))
                top = int(query.get("$top", len(records)))
                end = start + min(top, outer.page_size or top)
                body = {"results": records[start:end]}
                if outer.page_size and end < min(len(records), start + top):
                    base = outer.next_base or f"http://127.0.0.1:{outer.port}"
                    body["__next"] = f"{base}{BP}/{name}?$skiptoken={end}&$top={top - (end - start)}"
                return self._json({"d": body})

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def system(tmp_path):
    fake = System()
    (tmp_path / "password").write_text(PASSWORD + "\n")
    (tmp_path / "client-secret").write_text(CLIENT_SECRET)
    fake.password_file = str(tmp_path / "password")
    fake.secret_file = str(tmp_path / "client-secret")
    yield fake
    fake.close()


def source(system, **kw):
    base = {"base_url": f"http://127.0.0.1:{system.port}", "username": USER,
            "password_secret": system.password_file}
    if "token_url" in kw:
        base.pop("username"), base.pop("password_secret")
    return {**base, **kw}


def oauth(system, **kw):
    return source(system, **{"token_url": f"http://127.0.0.1:{system.port}/oauth/token",
                             "client_id": CLIENT_ID, "client_secret_secret": system.secret_file, **kw})


def connector(system, **kw):
    return S4HanaConnector(**({**source(system), **kw} if "token_url" not in kw else kw),
                           sleep=lambda s: None)


def text_of(documents):
    return "\n".join(segment.text for document in documents for segment in document.segments)


# gap T102: one asset per entity set of the service document (a name unsafe in a URL left out),
# include/exclude on names; Basic sign-in on every request, only reads.
def test_lists_the_entity_sets_of_each_service(system):
    c = connector(system)
    refs = [r.locator for r in c.list_assets()]
    assert refs == [f"sap/opu/odata/sap/API_BUSINESS_PARTNER/{n}" for n in
                    ("A_BusinessPartner", "A_AddressEmailAddress", "A_BusinessPartnerBank")]
    assert c.stats["services"] == 1 and c.stats["entity_sets"] == 3
    basic = "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
    assert system.auth_headers == [basic]
    assert all(m == "GET" for m, _ in system.requests)
    c = connector(system, include=["a_business*"], exclude=["*bank"])
    assert [r.locator.rsplit("/", 1)[1] for r in c.list_assets()] == ["A_BusinessPartner"]


# gap T102: a service the system does not have is counted; none at all fails the source; one the
# user may not use is s4hana_forbidden when no other is there.
def test_missing_and_refused_services(system):
    c = connector(system, services=[BP, "/sap/opu/odata/sap/API_MISSING_SRV"])
    assert len(list(c.list_assets())) == 3 and c.stats["services_not_found"] == 1
    with pytest.raises(SourceError, match="s4hana_service_missing"):
        list(connector(system, services=["/sap/opu/odata/sap/API_MISSING_SRV"]).list_assets())
    system.status_for = {BP + "/": 403}
    with pytest.raises(SourceError, match="s4hana_forbidden"):
        list(connector(system).list_assets())


# gap T102: records as rows: __metadata and navigation properties dropped, dates as ISO text,
# a complex value as JSON text; sampled reads the first sample_rows, counted by $count.
def test_records_are_rows(system):
    c = connector(system, sample_rows=3, sap_client="100")
    refs = {r.locator.rsplit("/", 1)[1]: r for r in c.list_assets()}
    documents, coverage, extra = c.scan(refs["A_BusinessPartner"])
    text = text_of(documents)
    assert "partner0.person@example.com" in text and "partner2.person@example.com" in text
    assert "partner3.person@example.com" not in text
    assert "1990-01-01T00:00:00Z" in text and "2023-11-14T22:13:20.123Z" in text
    assert "__deferred" not in text and "__metadata" not in text and "to_BusinessPartnerAddress" not in text
    assert coverage == "sampled:3/5" and extra["rows_read"] == 3 and extra["columns"] == 6
    assert "to_BusinessPartnerAddress" not in extra["column_names"]
    documents, coverage, _ = c.scan(refs["A_AddressEmailAddress"])
    text = text_of(documents)
    assert "x.person@example.com" in text and "y.person@example.org" in text
    assert "2020-01-01T00:00:00Z" in text and "A_AddressEmailAddressType" not in text
    assert coverage == "full"
    assert c.scan(refs["A_BusinessPartnerBank"]) == ([], "full", {"columns": 0, "column_names": [], "rows_total": 0})
    # every request to the system carries the client
    assert all("sap-client=100" in p for m, p in system.requests if m == "GET")


# gap T102: full pages by $skip when the server gives no __next, and by __next when it does.
def test_full_reads_by_skip_and_by_next(system, monkeypatch):
    monkeypatch.setattr(odata, "PAGE", 2)
    c = connector(system, mode="full")
    ref = next(r for r in c.list_assets() if r.locator.endswith("/A_BusinessPartner"))
    documents, coverage, extra = c.scan(ref)
    assert coverage == "full" and extra["rows_read"] == 5
    assert sum("$skip=" in p for _, p in system.requests) == 2  # 2, then 4
    system.requests.clear()
    system.page_size = 2
    monkeypatch.setattr(odata, "PAGE", 500)
    documents, coverage, extra = c.scan(ref)
    assert coverage == "full" and extra["rows_read"] == 5
    assert sum("$skiptoken=" in p for _, p in system.requests) == 2
    assert all("$format=json" in p for _, p in system.requests if "skiptoken" in p)
    # sampled also follows __next until it has its rows
    _, coverage, extra = connector(system, sample_rows=3).scan(ref)
    assert coverage == "sampled:3/5" and extra["rows_read"] == 3


# gap T102: a __next off the service (another host) is never followed: the credentials stay.
def test_a_next_link_elsewhere_is_refused(system):
    system.page_size = 2
    system.next_base = "http://evil.example:1"
    c = connector(system, mode="full")
    ref = next(r for r in c.list_assets() if r.locator.endswith("/A_BusinessPartner"))
    with pytest.raises(AssetReadError, match="next_link_unexpected"):
        c.scan(ref)
    system.next_base = f"http://127.0.0.1:{system.port}/other"
    with pytest.raises(AssetReadError, match="next_link_unexpected"):
        c.scan(ref)


# gap T102: full refuses a set past the extraction limit, before reading when $count gives the
# total, while paging when it does not; never cut short.
def test_size_limit(system, monkeypatch):
    c = connector(system, mode="full")
    ref = next(r for r in c.list_assets() if r.locator.endswith("/A_BusinessPartner"))
    monkeypatch.setattr(odata, "MAX_CELLS", 20)
    with pytest.raises(ScanError, match="sql_table_too_large"):
        c.scan(ref)
    assert not any("$top=500" in p for _, p in system.requests)  # refused before reading
    system.no_count = True
    monkeypatch.setattr(odata, "PAGE", 2)
    with pytest.raises(ScanError, match="sql_table_too_large"):
        c.scan(ref)
    # without $count, a sample's total is the rows read, estimated
    monkeypatch.setattr(odata, "MAX_CELLS", 1_000_000)
    _, coverage, extra = connector(system, sample_rows=2).scan(ref)
    assert coverage == "sampled:2/~2" and extra["rows_total_estimated"] is True


# gap T102: a server that ignores $skip (the same page again) is caught by the cell limit or a
# short page, never read forever.
def test_skip_ignored_ends(system, monkeypatch):
    system.ignore_skip = True
    system.no_count = True
    monkeypatch.setattr(odata, "PAGE", 2)
    monkeypatch.setattr(odata, "MAX_CELLS", 50)
    c = connector(system, mode="full")
    ref = next(r for r in c.list_assets() if r.locator.endswith("/A_BusinessPartner"))
    with pytest.raises(ScanError, match="sql_table_too_large"):
        c.scan(ref)


# gap T102: property names only: masked, with name-based candidates, no value read.
def test_property_names_only(system):
    c = connector(system, mode="metadata_only", mask=lambda name: f"<{name}>")
    ref = next(r for r in c.list_assets() if r.locator.endswith("/A_AddressEmailAddress"))
    documents, coverage, extra = c.scan(ref)
    assert documents == [] and coverage == "metadata_only"
    assert "<EmailAddress>" in extra["column_names"]
    assert {"column": "<EmailAddress>", "entity": "EMAIL"} in extra["name_based_candidates"]
    assert "x.person@example.com" not in json.dumps(extra)
    assert not any("$count" in p for _, p in system.requests)


# gap T102: OAuth 2.0 client credentials: the client authenticates at the token URL (and only
# there), the token goes to the system; a 401 renews it once.
def test_oauth_client_credentials(system):
    c = connector(system, **oauth(system))
    refs = list(c.list_assets())
    assert len(refs) == 3 and system.tokens_issued == 1
    assert set(system.auth_headers) == {f"Bearer {TOKEN}"}
    (header, body), = system.token_requests
    assert CLIENT_SECRET not in body.decode()  # in the Basic header, to the token URL only
    assert all(CLIENT_SECRET not in (h or "") for h in system.auth_headers)
    c._token = "expired"  # the system refuses it: one new token, then the read goes on
    documents, _, _ = c.scan(refs[0])
    assert documents and system.tokens_issued == 2
    wrong = connector(system, **oauth(system, client_id="other"))
    with pytest.raises(SourceError, match="s4hana_auth_failed"):
        list(wrong.list_assets())


def test_sign_in_failures_have_fixed_codes(system, tmp_path):
    (tmp_path / "wrong").write_text("not-it")
    with pytest.raises(SourceError, match="s4hana_auth_failed"):
        list(connector(system, password_secret=str(tmp_path / "wrong")).list_assets())
    assert len(system.requests) == 1  # a refused password is not sent again
    with pytest.raises(SourceError, match="s4hana_secret_unreadable"):
        list(connector(system, password_secret=str(tmp_path / "missing")).list_assets())
    with pytest.raises(SourceError, match="s4hana_unreachable"):
        list(S4HanaConnector(base_url="http://127.0.0.1:9", username=USER,
                             password_secret=system.password_file, sleep=lambda s: None).list_assets())
    with pytest.raises(SourceError, match="s4hana_unreachable"):
        list(connector(system, **oauth(system, token_url="http://127.0.0.1:9/token")).list_assets())


@pytest.mark.parametrize("prefix, status, code", [
    (BP + "/", 500, "s4hana_list_failed"), (BP + "/", 429, "s4hana_throttled"),
])
def test_listing_failures_have_fixed_codes(system, prefix, status, code):
    system.status_for = {prefix: status}
    with pytest.raises(SourceError, match=code):
        list(connector(system).list_assets())


# gap T102: one entity set's failure is that set's.
def test_asset_failures_are_the_assets(system):
    c = connector(system)
    ref = next(r for r in c.list_assets() if r.locator.endswith("/A_BusinessPartner"))
    system.status_for = {BP + "/A_BusinessPartner": 403}
    with pytest.raises(AssetReadError, match="permission_denied"):
        c.scan(ref)
    system.status_for = {BP + "/A_BusinessPartner": 400}
    with pytest.raises(AssetReadError, match="sql_read_failed"):
        c.scan(ref)
    system.sets.pop("A_BusinessPartner")
    system.status_for = {}
    with pytest.raises(AssetReadError, match="asset_vanished"):
        c.probe(ref)
    with pytest.raises(AssetReadError, match="sql_tables_are_read_as_rows"):
        c.read(ref)
    with pytest.raises(AssetReadError, match="sql_table_unreadable"):
        c.scan(type(ref)(locator="sap/opu/odata/sap/OTHER/A_X", filename="x", digest="x"))


def test_urls_services_and_sign_in_are_checked(system):
    assert check_base_url("https://my-s4.example.com/") == "https://my-s4.example.com"
    for bad, code in (("http://my-s4.example.com", "s4hana_endpoint_not_https"),
                      ("https://u:p@my-s4.example.com", "s4hana_endpoint_invalid"),
                      ("https://my-s4.example.com?sap-client=100", "s4hana_endpoint_invalid")):
        with pytest.raises(SourceError, match=code):
            check_base_url(bad)
    assert check_service("/sap/opu/odata/sap/API_SALES_ORDER_SRV;v=0002/") == \
        "/sap/opu/odata/sap/API_SALES_ORDER_SRV;v=0002"
    for bad in ("sap/opu/odata", "/sap/../oauth", "/sap/opu?x=1", "/sap/opu/odata/sap/A B"):
        with pytest.raises(SourceError, match="s4hana_service_invalid"):
            check_service(bad)
    with pytest.raises(SourceError, match="s4hana_auth_method_invalid"):  # both
        S4HanaConnector(**oauth(system), username=USER, password_secret=system.password_file)
    with pytest.raises(SourceError, match="s4hana_auth_method_invalid"):  # neither
        S4HanaConnector(base_url="https://my-s4.example.com")
    with pytest.raises(SourceError, match="s4hana_endpoint_not_https"):
        S4HanaConnector(**oauth(system, token_url="http://idp.example/token"))
    with pytest.raises(SourceError, match="s4hana_sap_client_invalid"):
        connector(system, sap_client="1000")
    assert s4hana.DEFAULT_SERVICES == [BP]


@pytest.mark.parametrize("field, value", [
    ("base_url", "http://my-s4.example.com"), ("services", ["no-slash"]), ("services", []),
    ("sap_client", "12"), ("mode", "everything"), ("password_secret", None),
    ("token_url", "https://my-s4.example.com/token"),
])
def test_bad_job_fields_are_refused(system, field, value):
    with pytest.raises(ValueError):
        Job.model_validate({"version": 1, "name": "s4", "source": {
            "kind": "s4hana", **source(system), field: value}})


def test_the_saved_form_has_two_sign_in_methods():
    fields = {"base_url": "https://my-s4.example.com", "sap_client": "100", "username": USER,
              "include": ["A_*"], "auth_method": "basic"}
    form, credentials = saved.parse("s4hana", fields, {"password": PASSWORD})
    source_fields, secret_fields = saved._source("s4hana", form, credentials)
    assert source_fields == {"kind": "s4hana", "base_url": "https://my-s4.example.com",
                             "services": [BP], "sap_client": "100", "include": ["A_*"],
                             "exclude": [], "mode": "sampled", "sample_rows": 1000,
                             "username": USER}
    assert secret_fields == {"password_secret": PASSWORD}
    oauth_fields = {"base_url": "https://my-s4.example.com", "token_url": "https://my-s4.example.com/sap/bc/sec/oauth2/token",
                    "client_id": CLIENT_ID, "username": USER, "auth_method": "client_credentials"}
    form, credentials = saved.parse("s4hana", oauth_fields, {"client_secret": CLIENT_SECRET})
    assert form["username"] is None  # the other method's field is not this one's
    source_fields, secret_fields = saved._source("s4hana", form, credentials)
    assert source_fields["token_url"].endswith("/oauth2/token") and "username" not in source_fields
    assert secret_fields == {"client_secret_secret": CLIENT_SECRET}
    Job.model_validate({"version": 1, "name": "s4", "source": {**source_fields, "client_secret_secret": "/x"}})
    assert saved.bound_fields("s4hana") == {"base_url", "sap_client", "username", "token_url", "client_id"}
    assert saved.hosts_of("s4hana", form) == ["my-s4.example.com", "my-s4.example.com"]
    assert [m.id for m in saved.METHODS["s4hana"]] == ["basic", "client_credentials"]
    for bad in ({"base_url": "http://my-s4.example.com"}, {"base_url": "https://my-s4.example.com?x=1"},
                {"services": ["../x"]},
                {"sap_client": "1"}, {"username": None}):
        with pytest.raises(saved.SavedSourceError):
            saved.parse("s4hana", {**fields, **bad}, {"password": PASSWORD})
    with pytest.raises(saved.SavedSourceError):  # the method's own secret, not the other's
        saved.parse("s4hana", fields, {"client_secret": CLIENT_SECRET})


# gap T102: Test Connection, then runs: findings in the entity sets, read again on every run; no
# value, password or token is stored.
@pytest.mark.parametrize("sign_in", ["basic", "oauth"])
def test_an_s4hana_job(system, tmp_path, sign_in):
    fields = source(system) if sign_in == "basic" else oauth(system)
    job = Job.model_validate({"version": 1, "name": "s4", "source": {"kind": "s4hana", **fields}})
    assert probe_source(build_connector(job, None)) == {
        "status": "ok", "assets": 3, "more": False, "first_asset_read": "ok"}
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    keyring = load_keyring(str(ring))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    config = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)
    run = lambda: run_job(job, store=store, pipeline=Pipeline(), keyring=keyring,  # noqa: E731
                          settings=Settings(provider="none", ocr=False), config=config)
    try:
        first = run()
        assert first.status == "completed", first.summary
        source_id = store.ensure_source(job.name, "s4hana")
        emails = {f.asset_id for f in store.findings_for_source(source_id) if f.entity == "EMAIL"}
        assert len(emails) == 2  # business partners and email addresses
        second = run()
        assert second.summary["assets"].get("skipped_unchanged", 0) == 0  # records are read again
        with store.engine.connect() as conn:
            stored = repr([conn.execute(sa.select(t)).all() for t in store_mod.metadata.sorted_tables])
        for kept_out in ("partner0.person@example.com", "x.person@example.com", PASSWORD,
                         CLIENT_SECRET, TOKEN):
            assert kept_out not in stored
    finally:
        store.close()
