"""SAP S/4HANA connector (gap T102) against a local fake of an S/4HANA system's OData v2 APIs: the
Business Partner service's service document, entity sets ($format=json, $top, $skip, server-side
paging by __next) and $count, Basic sign-in and an OAuth 2.0 client credentials token endpoint,
in SAP Gateway's JSON shapes, over invented data. Synthetic data only."""

import base64
import json
import os
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
import sqlalchemy as sa

from pii_app.audit.keys import LedgerKey, load_keyring
from pii_app.connectors import odata, s4hana
from pii_app.connectors.base import AssetReadError, SourceError
from pii_app.connectors.http import HttpStatus
from pii_app.connectors.s4hana import S4HanaConnector, check_base_url, check_service
from pii_app.jobs import ledger, saved
from pii_app.jobs.jobs import Job, RunnerConfig, build_connector, probe_source, run_job
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

BP = "/sap/opu/odata/sap/API_BUSINESS_PARTNER"
USER, PASSWORD = "SCANNER_COMM", "Fake-Comm-Passw0rd"
CLIENT_ID, CLIENT_SECRET = "scanner-client", "fake-client-secret-1"
TOKEN = "fake-s4-bearer-token"
POSTGRES_URL = os.getenv("PII_TEST_POSTGRES_URL")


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
        self.drop_orderby_next = False
        self.no_count = False
        self.ignore_skip = False
        self.expire_cursor_once = False
        self.expired_cursor_hits = 0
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
                has_continuation = "$skiptoken" in query or int(query.get("$skip", "0")) > 0
                if has_continuation and outer.expire_cursor_once:
                    outer.expire_cursor_once = False
                    outer.expired_cursor_hits += 1
                    return self._json({"error": {"code": "CURSOR_EXPIRED"}}, 400)
                rest = path.removeprefix(BP + "/")
                if rest == "":
                    assert query.get("$format") == "json"
                    return self._json({"d": {"EntitySets": [*outer.sets, "bad name"]}})
                if rest == "$metadata":
                    edmx = '''<?xml version="1.0"?>
                    <edmx:Edmx xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx">
                      <edmx:DataServices><Schema xmlns="http://schemas.microsoft.com/ado/2008/09/edm"
                        Namespace="API_BUSINESS_PARTNER">
                        <EntityType Name="A_BusinessPartnerType"><Key><PropertyRef Name="BusinessPartner"/></Key><Property Name="BusinessPartner" Type="Edm.String" Nullable="false" MaxLength="10"/><Property Name="FirstName" Type="Edm.String" MaxLength="40"/><Property Name="BirthDate" Type="Edm.DateTime"/><Property Name="SearchTerm1" Type="Edm.String"/></EntityType>
                        <EntityType Name="A_AddressEmailAddressType"><Property Name="AddressID" Type="Edm.String"/><Property Name="EmailAddress" Type="Edm.String" MaxLength="241"/></EntityType>
                        <EntityType Name="A_BusinessPartnerBankType"><Key><PropertyRef Name="BankIdentification"/></Key><Property Name="BankIdentification" Type="Edm.String" Nullable="false"/><Property Name="BankAccount" Type="Edm.String"/></EntityType>
                        <EntityContainer Name="API_BUSINESS_PARTNER_Entities">
                          <EntitySet Name="A_BusinessPartner" EntityType="API_BUSINESS_PARTNER.A_BusinessPartnerType"/>
                          <EntitySet Name="A_AddressEmailAddress" EntityType="API_BUSINESS_PARTNER.A_AddressEmailAddressType"/>
                          <EntitySet Name="A_BusinessPartnerBank" EntityType="API_BUSINESS_PARTNER.A_BusinessPartnerBankType"/>
                        </EntityContainer>
                      </Schema></edmx:DataServices></edmx:Edmx>'''
                    return self._send(200, edmx.encode(), "application/xml")
                name, _, tail = rest.partition("/")
                if name not in outer.sets:
                    return self._json({"error": {"code": "404"}}, 404)
                records = outer.sets[name]
                if tail == "$count":
                    if outer.no_count:
                        return self._json({"error": {"code": "501"}}, 501)
                    return self._send(200, str(len(records)).encode(), "text/plain")
                assert query.get("$format") == "json"
                order = query.get("$orderby")
                if order:
                    fields = order.split(",")
                    if records and any(field not in records[0] for field in fields):
                        return self._json({"error": {"code": "400"}}, 400)
                    records = sorted(records, key=lambda row: tuple(str(row.get(f, ""))
                                                                    for f in fields))
                start = int(query.get("$skiptoken") or (0 if outer.ignore_skip else query.get("$skip") or 0))
                top = int(query.get("$top", len(records)))
                end = start + min(top, outer.page_size or top)
                body = {"results": records[start:end]}
                if outer.page_size and end < min(len(records), start + top):
                    base = outer.next_base or f"http://127.0.0.1:{outer.port}"
                    next_query = f"$skiptoken={end}&$top={top - (end - start)}"
                    if order and not outer.drop_orderby_next:
                        next_query += f"&$orderby={order}"
                    body["__next"] = f"{base}{BP}/{name}?{next_query}"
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
    assert extra["column_types"]["BirthDate"] == "Edm.DateTime"
    documents, coverage, _ = c.scan(refs["A_AddressEmailAddress"])
    text = text_of(documents)
    assert "x.person@example.com" in text and "y.person@example.org" in text
    assert "2020-01-01T00:00:00Z" in text and "A_AddressEmailAddressType" not in text
    assert coverage == "full"
    documents, coverage, extra = c.scan(refs["A_BusinessPartnerBank"])
    assert coverage == "full" and extra["rows_total"] == 0
    assert extra["column_names"] == ["BankAccount", "BankIdentification"]
    # every request to the system carries the client
    assert all("sap-client=100" in p for m, p in system.requests if m == "GET")


def test_s4hana_primary_key_becomes_value_free_record_identity(system):
    from pii_app.schema import RecordIdentity

    c = connector(system, sample_rows=2)
    ref = next(r for r in c.list_assets() if r.locator.endswith("/A_BusinessPartner"))
    seen = []

    def fingerprint(values):
        seen.append(values)
        return RecordIdentity(key_id="test-key", digest=f"row-{len(seen)}")

    documents, _, extra = c.scan(ref, record_fingerprinter=fingerprint)
    identities = [segment.record_identity for document in documents for segment in document.segments
                  if segment.record_identity is not None]
    assert len(identities) == 2 and identities[0].digest != identities[1].digest
    assert seen == [[("BusinessPartner", "1000")], [("BusinessPartner", "1001")]]
    assert extra["record_identity_available"] is True and extra["records_without_identity"] == 0
    assert "1000" not in repr(identities)


# gap T102: full pages by $skip when the server gives no __next, and by __next when it does.
def test_full_reads_by_skip_and_by_next(system, monkeypatch):
    monkeypatch.setattr(odata, "PAGE", 2)
    c = connector(system, mode="full")
    ref = next(r for r in c.list_assets() if r.locator.endswith("/A_BusinessPartner"))
    documents, coverage, extra = c.scan(ref)
    assert coverage == "partial:odata_no_snapshot" and extra["rows_read"] == 5
    assert sum("$skip=" in p for _, p in system.requests) == 2  # 2, then 4
    system.requests.clear()
    system.page_size = 2
    monkeypatch.setattr(odata, "PAGE", 500)
    documents, coverage, extra = c.scan(ref)
    assert coverage == "partial:odata_no_snapshot" and extra["rows_read"] == 5
    assert sum("$skiptoken=" in p for _, p in system.requests) == 2
    assert all("$format=json" in p for _, p in system.requests if "skiptoken" in p)
    # sampled also follows __next until it has its rows
    _, coverage, extra = connector(system, sample_rows=3).scan(ref)
    assert coverage == "sampled:3/5" and extra["rows_read"] == 3


def test_large_full_reads_order_by_discovered_primary_keys(system, monkeypatch):
    monkeypatch.setattr(odata, "PAGE", 2)
    monkeypatch.setattr(odata, "MAX_CELLS", 20)
    system.sets["A_BusinessPartner"].reverse()
    system.page_size = 2
    c = connector(system, mode="full")
    ref = next(r for r in c.list_assets() if r.locator.endswith("/A_BusinessPartner"))
    parts, coverage, extra = c.scan(ref)
    documents = [document for part in parts for document in part.documents]
    text = text_of(documents)
    assert coverage == "partial:odata_no_snapshot"
    assert parts.metadata()["stable_key_ordering"] is True
    assert [text.index(str(key)) for key in range(1000, 1005)] == sorted(
        text.index(str(key)) for key in range(1000, 1005))
    ordered_requests = [path for method, path in system.requests if method == "GET"
                        and "$orderby" in path]
    assert ordered_requests and all("$orderby=BusinessPartner" in path
                                    for path in ordered_requests)


def test_a_continuation_that_drops_primary_key_order_is_refused(system, monkeypatch):
    monkeypatch.setattr(odata, "PAGE", 3)
    monkeypatch.setattr(odata, "MAX_CELLS", 24)
    system.page_size = 2
    system.drop_orderby_next = True
    c = connector(system, mode="full")
    ref = next(r for r in c.list_assets() if r.locator.endswith("/A_BusinessPartner"))
    parts, _, _ = c.scan(ref)
    assert isinstance(parts, odata.ODataParts)
    assert parts.key_columns == ["BusinessPartner"]
    with pytest.raises(AssetReadError, match="odata_ordering_not_preserved"):
        list(parts)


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


# gap T102: full reads use bounded parts above the in-memory limit, including when $count is not
# available; samples remain capped and coverage is never silently truncated.
def test_size_limit(system, monkeypatch):
    c = connector(system, mode="full")
    ref = next(r for r in c.list_assets() if r.locator.endswith("/A_BusinessPartner"))
    monkeypatch.setattr(odata, "MAX_CELLS", 20)
    parts, coverage, _ = c.scan(ref)
    assert isinstance(parts, odata.ODataParts) and coverage == "partial:odata_no_snapshot"
    assert not any("$top=500" in p for _, p in system.requests)
    system.no_count = True
    monkeypatch.setattr(odata, "PAGE", 2)
    parts, coverage, _ = c.scan(ref)
    assert isinstance(parts, odata.ODataParts) and coverage == "partial:odata_no_snapshot"
    assert sum(part.extra["rows_read"] for part in parts) == 5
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
    parts, _, _ = c.scan(ref)
    assert isinstance(parts, odata.ODataParts)
    with pytest.raises(AssetReadError, match="odata_page_repeated"):
        list(parts)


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


def test_metadata_only_reads_edmx_for_empty_entity_without_record_values(system):
    c = connector(system, mode="metadata_only", mask=lambda name: f"<{name}>")
    ref = next(r for r in c.list_assets() if r.locator.endswith("/A_BusinessPartnerBank"))
    system.requests.clear()
    documents, coverage, extra = c.scan(ref)
    assert documents == [] and coverage == "metadata_only"
    assert extra["column_names"] == ["<BankAccount>", "<BankIdentification>"]
    assert extra["column_types"]["<BankIdentification>"] == "Edm.String"
    assert extra["column_nullable"]["<BankIdentification>"] is False
    assert extra["column_primary_key"]["<BankIdentification>"] is True
    assert not any("A_BusinessPartnerBank?" in path for _, path in system.requests)
    assert any(path.endswith("/$metadata") for _, path in system.requests)


def test_edmx_rejects_entity_declarations(system, monkeypatch):
    c = connector(system, mode="metadata_only")
    service = c._services[BP]
    monkeypatch.setattr(service, "_send", lambda *_args: b"<!DOCTYPE x [<!ENTITY e SYSTEM 'file:///etc/passwd'>]>")
    with pytest.raises(AssetReadError, match="odata_metadata_invalid"):
        service.schema("A_BusinessPartner")


# sap R5: EDMX is parsed with defusedxml, DTDs forbidden in any encoding. A UTF-16 body hid
# its DOCTYPE and internal entity from the old byte check, and the entity was expanded.
def test_edmx_in_utf16_with_a_doctype_is_refused(system, monkeypatch):
    c = connector(system, mode="metadata_only")
    service = c._services[BP]
    edmx = ('<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE e [<!ENTITY n "planted">]>'
            '<Edmx><EntitySet Name="A_BusinessPartner" EntityType="N.T"/>'
            '<EntityType Name="T"><Property Name="X" Type="&n;"/></EntityType></Edmx>')
    monkeypatch.setattr(service, "_send", lambda *_args: edmx.encode("utf-16"))
    assert b"<!DOCTYPE" not in edmx.encode("utf-16").upper()  # what the old check looked for
    with pytest.raises(AssetReadError, match="odata_metadata_invalid"):
        service.schema("A_BusinessPartner")


# M2 nit: $metadata is fetched and parsed once per service, not once per entity set.
def test_edmx_is_read_once_per_service(system):
    c = connector(system, mode="metadata_only")
    service = c._services[BP]
    assert service.schema("A_BusinessPartner") and service.schema("A_BusinessPartnerBank")
    assert sum(1 for _, path in system.requests if "$metadata" in path) == 1


# sap R14: and it says so: no column names were read, so the coverage is partial, never
# metadata_only ("Column names only") with none
def test_metadata_only_never_reads_entity_values_when_edmx_is_unavailable(system, monkeypatch):
    c = connector(system, mode="metadata_only")
    service = c._services[BP]
    ref = next(r for r in c.list_assets() if r.locator.endswith("/A_BusinessPartner"))
    monkeypatch.setattr(service, "_send", lambda *_args: (_ for _ in ()).throw(HttpStatus(404)))
    monkeypatch.setattr(service, "records", lambda *_args, **_kwargs: pytest.fail("entity values read"))
    documents, coverage, extra = c.scan(ref)
    assert documents == [] and coverage == "partial:metadata_unavailable"
    assert extra["metadata_unavailable"] is True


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


def test_protocol_version_is_passed_to_reader_and_part_of_asset_identity(monkeypatch):
    seen_versions = []

    class Service:
        def __init__(self, _root, *, version, **_kwargs):
            seen_versions.append(version)

        def entity_sets(self):
            return ["People"]

    monkeypatch.setattr(s4hana, "ODataService", Service)
    common = {"base_url": "https://sap.example", "services": ["/odata"],
              "username": "SCANNER", "password_secret": "/run/secrets/password"}
    v2_connector = S4HanaConnector(**common, odata_version="v2")
    v4_connector = S4HanaConnector(**common, odata_version="v4")
    v2 = list(v2_connector.list_assets())[0]
    v4 = list(v4_connector.list_assets())[0]
    assert seen_versions == ["v2", "v4"]
    assert v2_connector.sap_capabilities.product == "s4hana_odata_v2"
    assert v4_connector.sap_capabilities.product == "s4hana_odata_v4"
    assert v2.digest == "s4hana:v2:sampled"
    assert v4.digest == "s4hana:v4:sampled"
    assert v2.locator == v4.locator
    with pytest.raises(SourceError, match="s4hana_odata_version_invalid"):
        S4HanaConnector(**common, odata_version="v3")


@pytest.mark.parametrize("field, value", [
    ("base_url", "http://my-s4.example.com"), ("services", ["no-slash"]), ("services", []),
    ("sap_client", "12"), ("mode", "everything"), ("password_secret", None),
    ("token_url", "https://my-s4.example.com/token"), ("odata_version", "v3"),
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
                             "odata_version": "v2",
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
    v4_fields, _ = saved.parse("s4hana", {**fields, "odata_version": "v4"},
                               {"password": PASSWORD})
    v4_source, _ = saved._source("s4hana", v4_fields, {"password": PASSWORD})
    assert v4_source["odata_version"] == "v4"
    Job.model_validate({"version": 1, "name": "s4-v4", "source": {
        **v4_source, "password_secret": "/x"}})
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
        manifest = store.run(first.run_id).versions
        assert manifest["connector_contract"] == {"kind": "s4hana_odata_v2", "version": "3"}
        assert manifest["result_schema_version"] == "1.2"
        assert manifest["extraction_version"] > 0
        assert manifest["store_schema_revision"] == store.schema_revision()
        source_id = store.ensure_source(job.name, "s4hana")
        emails = {f.asset_id for f in store.findings_for_source(source_id) if f.entity == "EMAIL"}
        assert len(emails) == 2  # business partners and email addresses
        partner_asset = next(a for a in store.assets_for_source(source_id)
                             if a.locator.endswith("A_BusinessPartner"))
        partner_emails = [f for f in store.findings_for_source(source_id)
                          if f.asset_id == partner_asset.id and f.entity == "EMAIL"]
        assert len(partner_emails) == 5
        assert all(f.record_identity_key_id and f.record_identity_digest for f in partner_emails)
        assert len({f.record_identity_digest for f in partner_emails}) == 5
        second = run()
        assert second.summary["assets"].get("skipped_unchanged", 0) == 0  # records are read again
        with store.engine.connect() as conn:
            stored = repr([conn.execute(sa.select(t)).all() for t in store_mod.metadata.sorted_tables])
        for kept_out in ("partner0.person@example.com", "x.person@example.com", PASSWORD,
                         CLIENT_SECRET, TOKEN):
            assert kept_out not in stored
    finally:
        store.close()


@pytest.mark.skipif(not POSTGRES_URL, reason="PII_TEST_POSTGRES_URL not set")
def test_an_s4hana_job_resumes_a_committed_page_in_the_postgres_ledger(
        system, tmp_path, monkeypatch):
    """A task retry resumes the sealed OData cursor and carries forward the committed prefix."""
    system.page_size = 2
    monkeypatch.setattr(odata, "MAX_CELLS", 20)
    monkeypatch.setattr(ledger, "CRASH_RETRY_MS", 0)
    fields = {**source(system), "mode": "full", "include": ["A_BusinessPartner"]}
    job = Job.model_validate({"version": 1, "name": "s4-ledger", "source": {
        "kind": "s4hana", **fields}, "ledger": True})
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    keyring = load_keyring(str(ring))
    assert POSTGRES_URL is not None
    engine = sa.create_engine(POSTGRES_URL)
    with engine.begin() as conn:
        existing = sa.MetaData()
        existing.reflect(bind=conn)
        existing.drop_all(bind=conn)
    engine.dispose()
    store_mod.migrate(POSTGRES_URL)
    store = Store(POSTGRES_URL)
    config = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)
    checkpoint = tmp_path / "ledger.key"
    checkpoint.write_bytes(secrets.token_bytes(32))
    checkpoint.chmod(0o600)
    settings = Settings(provider="none", ocr=False, ledger_key_file=str(checkpoint))
    key = LedgerKey(b"l" * 32)
    original = odata.ODataParts.__iter__
    interrupted = False

    def crash_after_first_part(parts):
        nonlocal interrupted
        for part in original(parts):
            yield part
            if not interrupted:
                interrupted = True
                raise RuntimeError("simulated worker loss")

    monkeypatch.setattr(odata.ODataParts, "__iter__", crash_after_first_part)
    try:
        queued = ledger.start_ledger_run(job, store=store, pipeline=Pipeline(), keyring=keyring,
                                         settings=settings, config=config, ledger_key=key)
        assert queued.status == "queued"
        worker = ledger.LedgerWorker(store, Pipeline(), keyring, settings, key,
                                     name="s4-ledger-worker", config=config)
        for _ in range(30):
            if not worker.step():
                break
        run = store.run(queued.run_id)
        assert run.status == "completed"
        assert run.versions["connector_contract"] == {
            "kind": "s4hana_odata_v2", "version": "3"}
        assert interrupted
        source_id = store.ensure_source(job.name, "s4hana")
        assets = store.assets_for_source(source_id)
        assert len(assets) == 1 and assets[0].coverage == "partial:odata_no_snapshot"
        emails = [finding for finding in store.findings_for_source(source_id)
                  if finding.entity == "EMAIL"]
        assert len(emails) == 5
    finally:
        store.close()


# sap R9: only a server cursor is kept; a read on $skip pages restarts (the test after this one)
@pytest.mark.parametrize(("page_size", "max_cells", "server_page_size", "expected_cursor"), [
    (3, 21, 2, "$skiptoken=2"),
])
@pytest.mark.parametrize("expire_cursor", [False, True])
def test_a_partial_odata_read_resumes_from_its_sealed_cursor(
        system, tmp_path, monkeypatch, page_size, max_cells, server_page_size, expected_cursor,
        expire_cursor):
    """sap R6: resume from a cursor, or rebuild from page one if the provider expired it."""
    monkeypatch.setattr(odata, "PAGE", page_size)
    monkeypatch.setattr(odata, "MAX_CELLS", max_cells)
    system.page_size = server_page_size
    job = Job.model_validate({"version": 1, "name": "s4-resume", "source": {
        "kind": "s4hana", **source(system), "mode": "full"}})
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    ledger = tmp_path / "ledger.key"
    ledger.write_bytes(secrets.token_bytes(32))
    ledger.chmod(0o600)
    keyring = load_keyring(str(ring))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    config = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)
    settings = Settings(provider="none", ocr=False, ledger_key_file=str(ledger))
    run = lambda: run_job(job, store=store, pipeline=Pipeline(), keyring=keyring,  # noqa: E731
                          settings=settings, config=config)
    original = odata.ODataParts.__iter__
    interrupted = False

    def fail_after_first_commit(parts):
        nonlocal interrupted
        for index, part in enumerate(original(parts)):
            yield part
            if index == 0 and not interrupted:
                interrupted = True
                raise AssetReadError("s4hana_unreachable")

    monkeypatch.setattr(odata.ODataParts, "__iter__", fail_after_first_commit)
    try:
        first = run()
        assert first.status == "partial"
        source_id = store.ensure_source(job.name, "s4hana")
        asset = next(a for a in store.assets_for_source(source_id)
                     if a.locator.endswith("A_BusinessPartner"))
        sealed = asset.asset_metadata["odata_checkpoint"]
        assert isinstance(sealed, str) and "skip=1" not in sealed
        assert asset.coverage.startswith("failed:")

        system.expire_cursor_once = expire_cursor
        request_start = len(system.requests)
        second = run()
        assert second.status == "completed", second.summary
        # sap R9 (the user, 2026-12-07): a cursor kept inside the first $top window either
        # expired or ends that window, and either way the entity is read again from page one
        assert second.summary["connector"].get("cursor_expired_restarts", 0) == 1
        resumed = [path for method, path in system.requests[request_start:]
                   if method == "GET" and "A_BusinessPartner" in path]
        assert system.expired_cursor_hits == int(expire_cursor)
        if not expire_cursor:
            assert any(expected_cursor in path for path in resumed)
        asset = next(a for a in store.assets_for_source(source_id)
                     if a.locator.endswith("A_BusinessPartner"))
        assert asset.coverage == "partial:odata_no_snapshot" \
            and "odata_checkpoint" not in asset.asset_metadata
        assert asset.asset_metadata["sap_scan_plan"] == {
            "product": "s4hana_odata_v2", "contract_version": "3",
            "mode": "full", "bounded": True,
            "resumable": True, "resume_key_required": True, "incremental": False,
            "consistent_snapshot": False, "partitioning": "none",
            "resume_strategy": "odata_cursor",
        }
        prefix_findings = [finding for finding in store.findings_for_source(source_id)
                           if finding.asset_id == asset.id]
        assert prefix_findings
        assert all(finding.last_seen_run_id == asset.last_scanned_run_id
                   for finding in prefix_findings)
    finally:
        store.close()


def _resume_env(system, tmp_path, name):
    job = Job.model_validate({"version": 1, "name": name, "source": {
        "kind": "s4hana", **source(system), "mode": "full"}})
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    key = tmp_path / "ledger.key"
    key.write_bytes(secrets.token_bytes(32))
    key.chmod(0o600)
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    settings = Settings(provider="none", ocr=False, ledger_key_file=str(key))
    config = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)
    keyring = load_keyring(str(ring))
    return job, store, lambda: run_job(job, store=store, pipeline=Pipeline(), keyring=keyring,
                                       settings=settings, config=config)


def _partners(store, job):
    source_id = store.ensure_source(job.name, "s4hana")
    asset = next(a for a in store.assets_for_source(source_id)
                 if a.locator.endswith("A_BusinessPartner"))
    emails = [f for f in store.findings_for_source(source_id)
              if f.asset_id == asset.id and f.entity == "EMAIL"]
    return asset, emails


# sap R6 (review B2): a server that pages inside our $top window with links of its own ends
# the window without a link; when the window was full, the read goes on with $skip, so no row
# past the first window is missed (it read 3 of 5 rows and ended "partial:odata_no_snapshot").
@pytest.mark.parametrize("server_page", [None, 1, 2, 3, 4])
def test_a_full_read_goes_on_past_a_window_the_server_paged(system, tmp_path, monkeypatch,
                                                            server_page):
    monkeypatch.setattr(odata, "PAGE", 3)  # our $top window: 3 of the 5 records
    monkeypatch.setattr(odata, "MAX_CELLS", 21)
    system.page_size = server_page
    job, store, run = _resume_env(system, tmp_path, "s4-window")
    try:
        assert run().status == "completed"
        asset, emails = _partners(store, job)
        assert asset.asset_metadata["rows_read"] == 5 and len(emails) == 5
    finally:
        store.close()


def _interrupt_after_first_part(monkeypatch):
    original = odata.ODataParts.__iter__
    state = {"failed": False}

    def fail_after_first_commit(parts):
        for index, part in enumerate(original(parts)):
            yield part
            if index == 0 and not state["failed"]:
                state["failed"] = True
                raise AssetReadError("s4hana_unreachable")

    monkeypatch.setattr(odata.ODataParts, "__iter__", fail_after_first_commit)


# sap R9 (review R4-B1; the user, 2026-12-07: "Restart that entity set"): a read resumed from a
# server cursor whose $top window ends where more rows may follow never takes $skip from a count
# kept across runs: the entity set is read again from page one, in the same run.
def test_a_resumed_read_restarts_where_its_window_ends(system, tmp_path, monkeypatch):
    monkeypatch.setattr(odata, "PAGE", 3)
    monkeypatch.setattr(odata, "MAX_CELLS", 21)
    system.page_size = 2
    job, store, run = _resume_env(system, tmp_path, "s4-window-resume")
    _interrupt_after_first_part(monkeypatch)
    try:
        assert run().status == "partial"
        start = len(system.requests)
        second = run()
        assert second.status == "completed"
        assert second.summary["connector"].get("cursor_expired_restarts") == 1
        reads = [p for m, p in system.requests[start:] if "A_BusinessPartner?" in p
                 and ("$skiptoken" in p or "$top=1&" not in p)]  # the one-record check aside
        at = next(i for i, p in enumerate(reads) if "$skiptoken=2" in p)  # the kept cursor
        assert "$skip" not in reads[at + 1]  # then page one, never $skip from a kept count
        asset, emails = _partners(store, job)
        assert asset.asset_metadata["rows_read"] == 5
        assert sum(e.last_seen_run_id == asset.last_scanned_run_id for e in emails) == 5
    finally:
        store.close()


# sap R9 (review R4-B1): the case the rule is for. A key-stable server cursor, a row before it
# deleted between runs: every row still there is read, and the deleted row's finding is no
# longer current. (Taking $skip from the kept count read 4 of the 5 places and never row 3.)
def test_a_delete_before_a_kept_cursor_misses_no_row(system, tmp_path, monkeypatch):
    monkeypatch.setattr(odata, "PAGE", 3)
    monkeypatch.setattr(odata, "MAX_CELLS", 21)
    system.page_size = 2
    deleted = {"n": 0}
    real_send = odata.ODataService._send

    def send(self, url, accept):
        # the kept cursor (issued before the delete) still points at the same next row, as a
        # key-based $skiptoken does; links issued after the delete are already right
        found = re.search(r"\$skiptoken=(\d+)", url)
        if found and deleted["n"]:
            url = url.replace(found.group(0), f"$skiptoken={int(found.group(1)) - deleted['n']}")
            deleted["n"] = 0
        return real_send(self, url, accept)

    monkeypatch.setattr(odata.ODataService, "_send", send)
    job, store, run = _resume_env(system, tmp_path, "s4-r9-delete")
    _interrupt_after_first_part(monkeypatch)
    try:
        assert run().status == "partial"
        first, emails = _partners(store, job)
        first_ids = {e.id for e in emails if e.last_seen_run_id == first.last_scanned_run_id}
        assert len(first_ids) == 2
        del system.sets["A_BusinessPartner"][0]  # a row before the cursor
        deleted["n"] = 1
        assert run().status == "completed"
        asset, emails = _partners(store, job)
        current = {e.id for e in emails if e.last_seen_run_id == asset.last_scanned_run_id}
        assert asset.asset_metadata["rows_read"] == 4 and len(current) == 4
        assert len(first_ids & current) == 1  # the deleted row's finding is not current
    finally:
        store.close()


# sap R9 (review R5-m2): a cursor kept in the entity's last $top window, with rows its window may
# still give, finishes the read from that cursor: no restart, no $skip, every row read.
def test_a_resume_in_the_last_window_finishes_from_its_cursor(system, tmp_path, monkeypatch):
    monkeypatch.setattr(odata, "PAGE", 4)
    monkeypatch.setattr(odata, "MAX_CELLS", 28)
    system.sets["A_BusinessPartner"] = [_partner(i) for i in range(7)]
    system.page_size = 2
    job, store, run = _resume_env(system, tmp_path, "s4-r9-last-window")
    original = odata.ODataParts.__iter__
    interrupted = False

    def fail_after_third_part(parts):
        nonlocal interrupted
        for index, part in enumerate(original(parts)):
            yield part
            if index == 2 and not interrupted:
                interrupted = True
                raise AssetReadError("s4hana_unreachable")

    monkeypatch.setattr(odata.ODataParts, "__iter__", fail_after_third_part)
    try:
        assert run().status == "partial"
        start = len(system.requests)
        second = run()
        assert second.status == "completed", second.summary
        assert second.summary["connector"].get("cursor_expired_restarts", 0) == 0
        reads = [path for _, path in system.requests[start:]
                 if "A_BusinessPartner?" in path and "$top=1&" not in path]
        assert reads and "$skiptoken" in reads[0]
        assert not any("$skip=" in path for path in reads)
        asset, emails = _partners(store, job)
        current = [e for e in emails if e.last_seen_run_id == asset.last_scanned_run_id]
        assert asset.asset_metadata["rows_read"] == 7 and len(current) == 7
    finally:
        store.close()

# sap R9: a $skip offset is never kept as a cursor. A row deleted before the offset would make
# a resumed read land one row late and never read the row it skipped, while the deleted row's
# finding was carried forward as current. A read interrupted on $skip pages restarts from page
# one instead (as RFC ROWSKIPS reads do), so every row there now is read and the deleted row's
# finding is no longer current.
def test_an_interrupted_skip_read_restarts_from_page_one(system, tmp_path, monkeypatch):
    monkeypatch.setattr(odata, "PAGE", 2)
    monkeypatch.setattr(odata, "MAX_CELLS", 10)  # one record a part, $skip paging
    job, store, run = _resume_env(system, tmp_path, "s4-skip-restart")
    original = odata.ODataParts.__iter__
    interrupted = False

    def fail_after_first_commit(parts):
        nonlocal interrupted
        for index, part in enumerate(original(parts)):
            yield part
            if index == 0 and not interrupted:
                interrupted = True
                raise AssetReadError("s4hana_unreachable")

    try:
        assert run().status == "completed"
        monkeypatch.setattr(odata.ODataParts, "__iter__", fail_after_first_commit)
        assert run().status == "partial"  # read partner0, then interrupted
        asset, emails = _partners(store, job)
        assert asset.coverage.startswith("failed:")
        assert "odata_checkpoint" not in asset.asset_metadata  # no offset kept
        first = [f for f in emails if f.last_seen_run_id == asset.last_scanned_run_id]
        assert len(first) == 1  # partner0's, the only row the interrupted read reached
        del system.sets["A_BusinessPartner"][0]  # deleted before the next read
        third = run()
        assert third.status == "completed", third.summary
        asset, emails = _partners(store, job)
        current = [f for f in emails if f.last_seen_run_id == asset.last_scanned_run_id]
        assert len(current) == 4  # partner1-partner4: none skipped
        assert first[0].id not in {f.id for f in current}  # the deleted row's is not current
        assert asset.asset_metadata["rows_read"] == 4
    finally:
        store.close()


# sap R20: an entity with no $count is read in parts whose number is not known in advance; while
# parts remain its progress never reads k/k, as if it were done.
def test_progress_of_an_uncounted_entity_never_reads_finished_early(system, tmp_path, monkeypatch):
    monkeypatch.setattr(odata, "PAGE", 2)
    monkeypatch.setattr(odata, "MAX_CELLS", 10)  # one record a part
    system.no_count = True
    job, store, run = _resume_env(system, tmp_path, "s4-progress")
    seen = []
    real = Store.record_asset

    def watch(self, lease, asset, *args, **kwargs):
        if asset.locator.endswith("A_BusinessPartner"):
            seen.append(asset.coverage)
        return real(self, lease, asset, *args, **kwargs)

    monkeypatch.setattr(Store, "record_asset", watch)
    try:
        assert run().status == "completed"
    finally:
        store.close()
    reading = [c.removeprefix("reading:").split("/") for c in seen if c.startswith("reading:")]
    assert len(reading) == 4 and seen[-1] == "partial:odata_no_snapshot"
    assert all(int(done) < int(total) for done, total in reading), seen


# sap R14: an empty entity whose service has no $count is read as one empty part, not zero parts
# (which crashed the run).
def test_an_empty_uncounted_entity_is_read_whole(system, tmp_path):
    system.no_count = True
    system.sets = {"A_BusinessPartnerBank": []}
    job, store, run = _resume_env(system, tmp_path, "s4-empty")
    try:
        assert run().status == "completed"
        source_id = store.ensure_source(job.name, "s4hana")
        [asset] = store.assets_for_source(source_id)
        assert asset.coverage == "partial:odata_no_snapshot"
        assert asset.asset_metadata["rows_read"] == 0
    finally:
        store.close()


def _interrupt_once(monkeypatch, starts):
    """The first ODataParts read stops after its first part; every read's start is recorded."""
    original = odata.ODataParts.__iter__
    state = {"interrupt": True}

    def iterate(parts):
        starts.append((parts.checkpoint is not None, parts.start_part))
        for index, part in enumerate(original(parts)):
            yield part
            if index == 0 and state["interrupt"]:
                state["interrupt"] = False
                raise AssetReadError("s4hana_unreachable")

    monkeypatch.setattr(odata.ODataParts, "__iter__", iterate)


def _bp(store, job):
    source_id = store.ensure_source(job.name, "s4hana")
    return next(a for a in store.assets_for_source(source_id)
                if a.locator.endswith("A_BusinessPartner"))


# sap R9: a saved cursor the provider answers with anything but 400/404/410 (SAP Gateway gives
# 500 for an expired $skiptoken) fails that read once; the failure keeps no cursor, so the next
# run reads from page one instead of failing on the same cursor every run.
def test_a_resumed_cursor_that_fails_is_not_kept(system, tmp_path, monkeypatch):
    monkeypatch.setattr(odata, "PAGE", 3)
    monkeypatch.setattr(odata, "MAX_CELLS", 21)
    system.page_size = 2  # server paging with $skiptoken
    job, store, run = _resume_env(system, tmp_path, "s4-cursor-500")
    starts = []
    _interrupt_once(monkeypatch, starts)
    real_send = odata.ODataService._send
    fail_cursor = {"on": False}

    def send(self, url, accept):
        if fail_cursor["on"] and "$skiptoken" in url:
            fail_cursor["on"] = False
            raise HttpStatus(500)
        return real_send(self, url, accept)

    monkeypatch.setattr(odata.ODataService, "_send", send)
    try:
        assert run().status == "partial"
        assert "odata_checkpoint" in _bp(store, job).asset_metadata
        fail_cursor["on"] = True
        assert run().status == "partial"
        asset = _bp(store, job)
        assert asset.coverage == "failed:sql_read_failed"
        assert "odata_checkpoint" not in asset.asset_metadata
        assert "read_in_parts" not in asset.asset_metadata
        third = run()
        assert third.status == "completed", third.summary
        assert starts[1] == (True, 1) and starts[2] == (False, 0)  # resumed, then page one
        assert _bp(store, job).coverage == "partial:odata_no_snapshot"
    finally:
        store.close()


# sap R9: a cursor is bound to the service root and protocol version it came from; after the
# source's base_url changes, the old cursor does not unseal and the read starts from page one
# (it used to fail next_link_unexpected on every run).
def test_a_moved_source_never_resumes_the_old_root_cursor(system, tmp_path, monkeypatch):
    monkeypatch.setattr(odata, "PAGE", 3)
    monkeypatch.setattr(odata, "MAX_CELLS", 21)
    system.page_size = 2
    job, store, run = _resume_env(system, tmp_path, "s4-moved")
    starts = []
    _interrupt_once(monkeypatch, starts)
    try:
        assert run().status == "partial"
        assert "odata_checkpoint" in _bp(store, job).asset_metadata
        moved = Job.model_validate({"version": 1, "name": job.name, "source": {
            **job.source.model_dump(), "base_url": f"http://localhost:{system.port}"}})
        system.next_base = f"http://localhost:{system.port}"  # its links name the new root
        outcome = run_job(moved, store=store, pipeline=Pipeline(),
                          keyring=load_keyring(str(tmp_path / "ring.json")),
                          settings=Settings(provider="none", ocr=False,
                                            ledger_key_file=str(tmp_path / "ledger.key")),
                          config=RunnerConfig(60, 120, 300))
        assert outcome.status == "completed", outcome.summary
        assert starts[1] == (False, 0)
        assert _bp(store, job).coverage == "partial:odata_no_snapshot"
    finally:
        store.close()


# sap R9 (review N1): a resumed read whose first request is throttled (429/503, or a budget
# wait the HTTP client turns into 429) keeps its cursor: throttling is the provider's state, not
# the cursor's, and the next run resumes where the read stopped instead of starting over.
def test_a_throttled_resume_keeps_its_cursor(system, tmp_path, monkeypatch):
    monkeypatch.setattr(odata, "PAGE", 3)
    monkeypatch.setattr(odata, "MAX_CELLS", 21)
    system.page_size = 2
    job, store, run = _resume_env(system, tmp_path, "s4-throttled")
    starts = []
    _interrupt_once(monkeypatch, starts)
    real_send = odata.ODataService._send
    throttle = {"on": False}

    def send(self, url, accept):
        if throttle["on"] and "$skiptoken" in url:
            throttle["on"] = False
            raise HttpStatus(429)
        return real_send(self, url, accept)

    monkeypatch.setattr(odata.ODataService, "_send", send)
    try:
        assert run().status == "partial"
        throttle["on"] = True
        run()
        asset = _bp(store, job)
        assert asset.coverage == "failed:throttled"
        assert "odata_checkpoint" in asset.asset_metadata
        assert asset.asset_metadata["read_in_parts"] == 1
        assert run().status == "completed"
        assert starts[1] == (True, 1) and starts[2] == (True, 1)  # resumed both times
    finally:
        store.close()


# sap R9 (review N2): the S/4 asset digest covers the SAP client, so a source moved to another
# client never resumes the old client's cursor; it reads from page one with the new client.
def test_another_sap_client_never_resumes_the_old_clients_cursor(system, tmp_path, monkeypatch):
    monkeypatch.setattr(odata, "PAGE", 3)
    monkeypatch.setattr(odata, "MAX_CELLS", 21)
    system.page_size = 2
    job, store, run = _resume_env(system, tmp_path, "s4-client")
    job = Job.model_validate({"version": 1, "name": job.name, "source": {
        **job.source.model_dump(), "sap_client": "100"}})
    settings = Settings(provider="none", ocr=False, ledger_key_file=str(tmp_path / "ledger.key"))
    keyring = load_keyring(str(tmp_path / "ring.json"))
    starts = []
    _interrupt_once(monkeypatch, starts)
    try:
        first = run_job(job, store=store, pipeline=Pipeline(), keyring=keyring,
                        settings=settings, config=RunnerConfig(60, 120, 300))
        assert first.status == "partial"
        assert "odata_checkpoint" in _bp(store, job).asset_metadata
        assert _bp(store, job).asset_digest.endswith(":client=100")
        moved = Job.model_validate({"version": 1, "name": job.name, "source": {
            **job.source.model_dump(), "sap_client": "200"}})
        before = len(system.requests)
        outcome = run_job(moved, store=store, pipeline=Pipeline(), keyring=keyring,
                          settings=settings, config=RunnerConfig(60, 120, 300))
        assert outcome.status == "completed", outcome.summary
        assert starts[1] == (False, 0)
        reads = [p for m, p in system.requests[before:] if m == "GET" and BP + "/" in p]
        assert reads and not any("sap-client=100" in p for p in reads)
    finally:
        store.close()


# sap R9 (review N2): the cursor's sealing context names the tenant, S/4's client or
# SuccessFactors' company, so a cursor sealed for one never unseals for another.
def test_the_cursor_context_names_the_tenant():
    from types import SimpleNamespace

    from pii_app.jobs.jobs import odata_checkpoint_context

    def context(**fields):
        return odata_checkpoint_context("base", "product", SimpleNamespace(**fields))

    s4 = {"base_url": "https://s4.example.com"}
    assert context(**s4, sap_client="100") != context(**s4, sap_client="200")
    assert context(**s4, sap_client="100") != context(**s4, sap_client=None)
    sf = {"api_url": "https://api4.successfactors.com"}
    assert context(**sf, company_id="ACME") != context(**sf, company_id="OTHERCO")


# sap R14 (review N3): a gateway that stops serving $metadata leaves the columns unread, not
# dropped: the previous read's columns stay, no schema drift is reported for the object, and
# the coverage says partial:metadata_unavailable.
def test_metadata_unavailable_keeps_the_columns_and_reports_no_drift(system, tmp_path):
    job, store, run = _resume_env(system, tmp_path, "s4-meta-gone")
    meta_job = Job.model_validate({"version": 1, "name": job.name, "source": {
        **job.source.model_dump(), "mode": "metadata_only"}})
    settings = Settings(provider="none", ocr=False)
    keyring = load_keyring(str(tmp_path / "ring.json"))
    events = []
    store_enqueue = store.enqueue_event

    def enqueue(lease, kind, payload, *args, **kwargs):
        events.append(kind)
        return store_enqueue(lease, kind, payload, *args, **kwargs)

    store.enqueue_event = enqueue
    meta = lambda: run_job(meta_job, store=store, pipeline=Pipeline(), keyring=keyring,  # noqa: E731
                           settings=settings, config=RunnerConfig(60, 120, 300))
    try:
        assert meta().status == "completed"
        before = _bp(store, job).asset_metadata
        assert before["column_names"]
        system.status_for = {BP + "/$metadata": 404}
        second = meta()
        asset = _bp(store, job)
        assert asset.coverage == "partial:metadata_unavailable"
        assert asset.asset_metadata["column_names"] == before["column_names"]
        assert asset.asset_metadata["columns"] == before["columns"]
        assert not second.summary.get("schema_drift")
        assert "schema_drift" not in events
    finally:
        store.close()
