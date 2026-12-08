"""SAP SuccessFactors connector (gap T103) against a local fake of an instance's API host: the
OAuth 2.0 SAML bearer token endpoint (/oauth/token, which checks the assertion's XML signature
over its canonical form with the registered certificate's public key, as SuccessFactors does) and
the OData v2 API (/odata/v2: entities, $top, $skip, __next paging, $count), in its documented
shapes, over invented data. Synthetic data only."""

import base64
import hashlib
import json
import secrets
import threading
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
import sqlalchemy as sa
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa

from pii_app.audit.keys import load_keyring
from pii_app.connectors import odata, successfactors
from pii_app.connectors.base import AssetReadError, SourceError
from pii_app.connectors.successfactors import (
    SuccessFactorsConnector,
    check_api_url,
    private_key,
    saml_assertion,
)
from pii_app.jobs import saved
from pii_app.jobs.jobs import Job, RunnerConfig, build_connector, probe_source, run_job
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

COMPANY, API_KEY, API_USER = "ACMEDEV", "ZmFrZS1hcGkta2V5LTEyMzQ1", "sfapi_scanner"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                        serialization.NoEncryption()).decode()
KEY_BODY = PEM.splitlines()[1]  # a line of the key's base64, to look for in what is sent
TOKEN = "fake-sf-bearer-token"
BASIC_USER, PASSWORD = "sfadmin", "Fake-SF-Passw0rd"
DSIG = "{http://www.w3.org/2000/09/xmldsig#}"
SAML = "{urn:oasis:names:tc:SAML:2.0:assertion}"
ROOT = "/odata/v2/"


def verify_assertion(xml: bytes, public_key) -> ET.Element:
    """What SuccessFactors checks, done independently of the connector: the digest over the
    canonical assertion without its Signature (enveloped-signature, then C14N), and the RSA-SHA256
    signature over the canonical SignedInfo. Raises on any mismatch."""
    text = xml.decode()
    root = ET.fromstring(text)
    signature = root.find(f"{DSIG}Signature")
    signed_info = signature.find(f"{DSIG}SignedInfo")
    reference = signed_info.find(f"{DSIG}Reference")
    assert reference.get("URI") == "#" + root.get("ID")
    assert [t.get("Algorithm") for t in reference.find(f"{DSIG}Transforms")] == [
        "http://www.w3.org/2000/09/xmldsig#enveloped-signature", "http://www.w3.org/2001/10/xml-exc-c14n#"]
    unsigned = ET.canonicalize(text, exclude_tags={f"{DSIG}Signature"})
    digest = base64.b64encode(hashlib.sha256(unsigned.encode()).digest()).decode()
    assert digest == reference.find(f"{DSIG}DigestValue").text, "digest mismatch"
    ET.register_namespace("ds", DSIG[1:-1])
    canonical_signed_info = ET.canonicalize(ET.tostring(signed_info, encoding="unicode"))
    public_key.verify(base64.b64decode(signature.find(f"{DSIG}SignatureValue").text),
                      canonical_signed_info.encode(), padding.PKCS1v15(), hashes.SHA256())
    return root


def _person(i):
    return {"__metadata": {"uri": f"https://x/odata/v2/PerEmail(personIdExternal='{i}')", "type": "SFOData.PerEmail"},
            "personIdExternal": f"p{i}", "emailAddress": f"emp{i}.person@example.com",
            "lastModifiedDateTime": "/Date(1700000000000+0000)/",
            "emailTypeNav": {"__deferred": {"uri": "https://x/odata/v2/PerEmail/emailTypeNav"}}}


class Instance:
    """The fake instance: entities with records, one the API user may not read, failure switches."""

    def __init__(self):
        self.entities = {
            "User": [{"__metadata": {"type": "SFOData.User"}, "userId": "u1", "firstName": "Ana",
                      "lastName": "Example", "email": "x.person@example.com",
                      "dateOfBirth": "/Date(631152000000)/",
                      "manager": {"__deferred": {"uri": "https://x/odata/v2/User('u1')/manager"}}}],
            "PerEmail": [_person(i) for i in range(5)],
            "PerPhone": [],
        }
        self.forbidden = {"PerNationalId"}  # role-based permissions: no read access
        self.public_key = KEY.public_key()
        self.requests: list[tuple[str, str]] = []
        self.bodies: list[bytes] = []
        self.auth_headers: list[str | None] = []
        self.assertions: list[ET.Element] = []
        self.status_for: dict[str, int] = {}
        self.page_size: int | None = None
        self.next_base: str | None = None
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
                outer.bodies.append(body)
                if self.path != "/oauth/token":  # /oauth/idp, or anything else
                    return self._json({"error": "not_found"}, 404)
                return outer.token(self, parse_qs(body.decode()))

            def do_GET(self):
                parts = urlsplit(self.path)
                path = unquote(parts.path)
                query = {k: v[0] for k, v in parse_qs(parts.query).items()}
                outer.requests.append(("GET", self.path))
                outer.auth_headers.append(self.headers.get("Authorization"))
                basic = "Basic " + base64.b64encode(f"{BASIC_USER}@{COMPANY}:{PASSWORD}".encode()).decode()
                if self.headers.get("Authorization") not in (basic, f"Bearer {TOKEN}"):
                    return self._json({"error": {"code": "401"}}, 401)
                for prefix, status in outer.status_for.items():
                    if path.startswith(prefix):
                        return self._json({"error": {"code": str(status)}}, status)
                if not path.startswith(ROOT):
                    return self._json({"error": "not_found"}, 404)
                name, _, tail = path.removeprefix(ROOT).partition("/")
                if name == "$metadata":
                    edmx = '''<?xml version="1.0"?>
                    <edmx:Edmx xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx">
                      <edmx:DataServices><Schema xmlns="http://schemas.microsoft.com/ado/2008/09/edm"
                        Namespace="SFOData">
                        <EntityType Name="PerEmail"><Key><PropertyRef Name="personIdExternal"/></Key><Property Name="personIdExternal" Type="Edm.String" Nullable="false"/><Property Name="emailAddress" Type="Edm.String"/><Property Name="lastModifiedDateTime" Type="Edm.DateTime"/></EntityType>
                        <EntityType Name="User"><Property Name="userId" Type="Edm.String"/><Property Name="email" Type="Edm.String"/><Property Name="dateOfBirth" Type="Edm.DateTime"/></EntityType>
                        <EntityType Name="PerPhone"><Property Name="phoneNumber" Type="Edm.String"/></EntityType>
                        <EntityContainer Name="SFOData"><EntitySet Name="PerEmail" EntityType="SFOData.PerEmail"/><EntitySet Name="User" EntityType="SFOData.User"/><EntitySet Name="PerPhone" EntityType="SFOData.PerPhone"/></EntityContainer>
                      </Schema></edmx:DataServices></edmx:Edmx>'''
                    return self._send(200, edmx.encode(), "application/xml")
                if name in outer.forbidden:
                    return self._json({"error": {"code": "COE_PERMISSION_DENIED"}}, 403)
                if name not in outer.entities:
                    return self._json({"error": {"code": "COE_GENERAL_BAD_REQUEST"}}, 400)
                records = outer.entities[name]
                if tail == "$count":
                    return self._send(200, str(len(records)).encode(), "text/plain")
                assert query.get("$format") == "json"
                order = query.get("$orderby")
                if order and records and any(field not in records[0] for field in order.split(",")):
                    return self._json({"error": {"code": "COE_GENERAL_BAD_REQUEST"}}, 400)
                if order:
                    fields = order.split(",")
                    records = sorted(records, key=lambda row: tuple(str(row.get(f, ""))
                                                                    for f in fields))
                start = int(query.get("$skiptoken") or query.get("$skip") or 0)
                top = int(query.get("$top", len(records)))
                end = start + min(top, outer.page_size or top)
                body = {"results": records[start:end]}
                if outer.page_size and end < min(len(records), start + top):
                    base = outer.next_base or f"http://127.0.0.1:{outer.port}"
                    next_query = f"$skiptoken={end}&$top={top - (end - start)}"
                    if order:
                        next_query += f"&$orderby={order}"
                    body["__next"] = f"{base}{ROOT}{name}?{next_query}"
                return self._json({"d": body})

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def token(self, h, form):
        if form.get("grant_type") != ["urn:ietf:params:oauth:grant-type:saml2-bearer"]:
            return h._json({"error": "unsupported_grant_type"}, 400)
        if form.get("company_id") != [COMPANY] or form.get("client_id") != [API_KEY]:
            return h._json({"error": "invalid_client"}, 401)
        try:
            root = verify_assertion(base64.b64decode(form["assertion"][0], validate=True), self.public_key)
        except Exception:
            return h._json({"error": "invalid_grant", "error_description": "signature"}, 401)
        self.assertions.append(root)
        name_id = root.find(f"{SAML}Subject/{SAML}NameID").text
        api_key = root.find(f"{SAML}AttributeStatement/{SAML}Attribute/{SAML}AttributeValue").text
        until = root.find(f"{SAML}Conditions").get("NotOnOrAfter")
        if name_id != API_USER or api_key != API_KEY or until <= datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"):
            return h._json({"error": "invalid_grant"}, 401)
        self.tokens_issued += 1
        return h._json({"access_token": TOKEN, "token_type": "Bearer", "expires_in": 86399})

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def instance(tmp_path):
    fake = Instance()
    (tmp_path / "key.pem").write_text(PEM)
    (tmp_path / "password").write_text(PASSWORD)
    fake.key_file = str(tmp_path / "key.pem")
    fake.password_file = str(tmp_path / "password")
    yield fake
    fake.close()


def source(instance, **kw):
    base = {"api_url": f"http://127.0.0.1:{instance.port}", "company_id": COMPANY,
            "client_id": API_KEY, "user_id": API_USER, "private_key_secret": instance.key_file}
    if "username" in kw:
        for name in ("client_id", "user_id", "private_key_secret"):
            base.pop(name)
    return {**base, **kw}


def basic(instance, **kw):
    return source(instance, **{"username": BASIC_USER, "password_secret": instance.password_file, **kw})


def connector(instance, **kw):
    return SuccessFactorsConnector(**source(instance, **kw), sleep=lambda s: None)


def text_of(documents):
    return "\n".join(segment.text for document in documents for segment in document.segments)


# gap T103: a signed SAML assertion exchanged for a token at /oauth/token; the private key never
# sent, /oauth/idp never asked; the token on every API request.
def test_saml_bearer_sign_in(instance):
    c = connector(instance, entities=["User", "PerEmail"])
    assert [r.locator for r in c.list_assets()] == ["User", "PerEmail"]
    assert instance.tokens_issued == 1
    assert [p for m, p in instance.requests if m == "POST"] == ["/oauth/token"]
    sent = b"".join(instance.bodies).decode()
    assert KEY_BODY not in sent and "PRIVATE KEY" not in sent
    assert set(instance.auth_headers) == {f"Bearer {TOKEN}"}
    (root,) = instance.assertions
    recipient = root.find(f"{SAML}Subject/{SAML}SubjectConfirmation/{SAML}SubjectConfirmationData").get("Recipient")
    assert recipient == f"http://127.0.0.1:{instance.port}/oauth/token"
    assert root.find(f"{SAML}Issuer").text == "www.successfactors.com"


# gap T103: the fake's check is a real one: a signature over other bytes, a changed assertion or
# another key are refused, so the test above proves the signature is right.
def test_the_assertion_signature_is_checked():
    xml = saml_assertion(KEY, user_id=API_USER, api_key=API_KEY, recipient="https://h/oauth/token",
                         now=time.time())
    verify_assertion(xml, KEY.public_key())
    tampered = xml.replace(API_USER.encode(), b"someone_else")
    with pytest.raises(AssertionError, match="digest"):
        verify_assertion(tampered, KEY.public_key())
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(InvalidSignature):
        verify_assertion(xml, other.public_key())
    signed_info_changed = xml.replace(b"xmldsig-more#rsa-sha256", b"xmldsig-more#rsa-sha512")
    with pytest.raises(InvalidSignature):  # the digest still matches; SignedInfo is signed
        verify_assertion(signed_info_changed, KEY.public_key())
    # values that need escaping stay canonical and signed
    odd = saml_assertion(KEY, user_id='a&b<c>"d', api_key=API_KEY, recipient='https://h/t?a=1&b="2"',
                         now=time.time())
    root = verify_assertion(odd, KEY.public_key())
    assert root.find(f"{SAML}Subject/{SAML}NameID").text == 'a&b<c>"d'
    assert ET.canonicalize(odd.decode()) == odd.decode()  # already in canonical form


def test_wrong_keys_and_users_are_refused(instance, tmp_path):
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    (tmp_path / "other.pem").write_text(other.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption()).decode())
    with pytest.raises(SourceError, match="successfactors_auth_failed"):
        list(connector(instance, private_key_secret=str(tmp_path / "other.pem")).list_assets())
    with pytest.raises(SourceError, match="successfactors_auth_failed"):
        list(connector(instance, user_id="someone").list_assets())
    with pytest.raises(SourceError, match="successfactors_auth_failed"):
        list(connector(instance, company_id="OTHERCO").list_assets())
    (tmp_path / "broken.pem").write_text("-----BEGIN PRIVATE KEY-----\nnot a key\n-----END PRIVATE KEY-----\n")
    with pytest.raises(SourceError, match="successfactors_key_invalid"):
        list(connector(instance, private_key_secret=str(tmp_path / "broken.pem")).list_assets())
    ec_key = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    (tmp_path / "ec.pem").write_bytes(ec_key)
    with pytest.raises(SourceError, match="successfactors_key_invalid"):
        list(connector(instance, private_key_secret=str(tmp_path / "ec.pem")).list_assets())
    with pytest.raises(SourceError, match="successfactors_secret_unreadable"):
        list(connector(instance, private_key_secret=str(tmp_path / "missing")).list_assets())
    with pytest.raises(SourceError, match="successfactors_unreachable"):
        list(SuccessFactorsConnector(**source(instance, api_url="http://127.0.0.1:9"),
                                     sleep=lambda s: None).list_assets())


# gap T103: the key as SuccessFactors shows it (bare base64), or a file holding the key and the
# certificate, both load.
def test_key_forms():
    der = KEY.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    bare = base64.b64encode(der).decode()
    assert private_key(bare).private_numbers() == KEY.private_numbers()
    with_cert = "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n" + PEM
    assert private_key(with_cert).private_numbers() == KEY.private_numbers()
    with pytest.raises(SourceError, match="successfactors_key_invalid"):
        private_key("not base64 at all!")


# gap T103: Basic sends username@company_id with the password, and is not retried on a 401.
def test_basic_sign_in(instance, tmp_path):
    c = SuccessFactorsConnector(**basic(instance, entities=["User"]), sleep=lambda s: None)
    assert [r.locator for r in c.list_assets()] == ["User"]
    assert not any(m == "POST" for m, _ in instance.requests)
    (tmp_path / "wrong").write_text("nope")
    instance.requests.clear()
    with pytest.raises(SourceError, match="successfactors_auth_failed"):
        list(SuccessFactorsConnector(**basic(instance, password_secret=str(tmp_path / "wrong")),
                                     sleep=lambda s: None).list_assets())
    assert len(instance.requests) == 1


# gap T103: each entity listed after one record is read; one the API user may not read (403) or
# that is not in the instance (400) is counted; none readable fails the source.
def test_entities_listed_and_refused(instance):
    c = connector(instance)
    assert [r.locator for r in c.list_assets()] == ["User", "PerEmail", "PerPhone"]
    assert c.stats["entities_not_permitted"] == 7 and c.stats["entities"] == 3
    with pytest.raises(SourceError, match="successfactors_forbidden"):
        list(connector(instance, entities=["PerNationalId", "EmpJob"]).list_assets())
    instance.status_for = {ROOT: 500}
    with pytest.raises(SourceError, match="successfactors_list_failed"):
        list(connector(instance).list_assets())


def test_effective_date_parameters_are_pinned_in_entity_pages_and_asset_identity(instance):
    instance.page_size = 2
    first = connector(instance, entities=["PerEmail"], mode="full",
                      as_of_date="2025-03-04", filter_parent_date=True)
    ref = next(first.list_assets())
    parts, _, _ = first.scan(ref)
    assert list(parts)
    entity_requests = [urlsplit(path) for method, path in instance.requests
                       if method == "GET" and "/PerEmail" in path]
    assert entity_requests
    assert all(parse_qs(request.query).get("asOfDate") == ["2025-03-04"]
               for request in entity_requests)
    assert all(parse_qs(request.query).get("filterParentDate") == ["true"]
               for request in entity_requests)
    assert ref.metadata["effective_dating"] == {
        "mode": "as_of", "as_of_date": "2025-03-04", "filter_parent_date": True}
    second = connector(instance, entities=["PerEmail"], mode="full", as_of_date="2025-03-05")
    assert next(second.list_assets()).digest != ref.digest
    history = connector(instance, entities=["PerEmail"], mode="full",
                        from_date="2024-01-01", to_date="2024-12-31")
    history_ref = next(history.list_assets())
    history_parts, _, _ = history.scan(history_ref)
    assert list(history_parts)
    history_requests = [urlsplit(path) for method, path in instance.requests
                        if method == "GET" and "/PerEmail" in path
                        and ("fromDate" in path or "toDate" in path)]
    assert history_requests
    assert all(parse_qs(request.query).get("fromDate") == ["2024-01-01"]
               and parse_qs(request.query).get("toDate") == ["2024-12-31"]
               for request in history_requests)


@pytest.mark.parametrize("scope", [
    {"as_of_date": "2025-01-01", "from_date": "2025-01-01", "to_date": "2025-12-31"},
    {"from_date": "2025-01-01"},
    {"from_date": "2025-12-31", "to_date": "2025-01-01"},
    {"as_of_date": "2025-02-30"},
])
def test_invalid_effective_date_scopes_are_rejected(instance, scope):
    with pytest.raises(ValueError):
        Job.model_validate({"version": 1, "name": "sf", "source": {
            "kind": "successfactors", **source(instance), **scope}})


# gap T103: records as rows (navigation and __metadata dropped, dates ISO); sampled, full by
# $skip and by __next, a __next elsewhere refused, the size limit, property names only.
def test_records_modes_and_paging(instance, monkeypatch):
    c = connector(instance, sample_rows=2)
    refs = {r.locator: r for r in c.list_assets()}
    documents, coverage, extra = c.scan(refs["PerEmail"])
    text = text_of(documents)
    assert "emp0.person@example.com" in text and "emp2.person@example.com" not in text
    assert "2023-11-14T22:13:20Z" in text and "emailTypeNav" not in text and "SFOData" not in text
    assert coverage == "sampled:2/5" and extra["columns"] == 3
    documents, coverage, _ = c.scan(refs["User"])
    assert "x.person@example.com" in text_of(documents) and "1990-01-01T00:00:00Z" in text_of(documents)
    assert coverage == "full"
    monkeypatch.setattr(odata, "PAGE", 2)
    full = connector(instance, mode="full")
    _, coverage, extra = full.scan(refs["PerEmail"])
    assert coverage == "partial:odata_no_snapshot" and extra["rows_read"] == 5
    instance.page_size = 2
    monkeypatch.setattr(odata, "PAGE", 500)
    _, coverage, extra = full.scan(refs["PerEmail"])
    assert coverage == "partial:odata_no_snapshot" and extra["rows_read"] == 5
    assert sum("$skiptoken=" in p for _, p in instance.requests) == 2
    instance.next_base = "http://evil.example:1"
    with pytest.raises(AssetReadError, match="next_link_unexpected"):
        full.scan(refs["PerEmail"])
    instance.next_base = None
    monkeypatch.setattr(odata, "MAX_CELLS", 10)
    # sap R6: a full entity beyond the in-memory limit uses bounded page parts.
    parts, coverage, extra = full.scan(refs["PerEmail"])
    assert isinstance(parts, odata.ODataParts) and coverage == "partial:odata_no_snapshot" and extra == {}
    batches = list(parts)
    assert [part.number for part in batches] == [1, 2, 3]
    assert sum(part.extra["rows_read"] for part in batches) == 5
    assert batches[-1].last and parts.snapshot is False
    names = connector(instance, mode="metadata_only", mask=lambda n: f"<{n}>")
    documents, coverage, extra = names.scan(refs["PerEmail"])
    assert documents == [] and coverage == "metadata_only"
    assert extra["column_types"]["<emailAddress>"] == "Edm.String"
    assert extra["column_primary_key"]["<personIdExternal>"] is True
    assert {"column": "<emailAddress>", "entity": "EMAIL"} in extra["name_based_candidates"]
    assert instance.requests[-1][1].endswith("/$metadata")
    assert "emp0" not in json.dumps(extra)


# gap T103: one entity's failure is that entity's; an expired token is renewed once.
def test_asset_failures_and_token_renewal(instance):
    c = connector(instance)
    refs = {r.locator: r for r in c.list_assets()}
    instance.status_for = {ROOT + "PerEmail": 403}
    with pytest.raises(AssetReadError, match="permission_denied"):
        c.scan(refs["PerEmail"])
    instance.status_for = {}
    with pytest.raises(AssetReadError, match="sql_table_unreadable"):
        c.scan(type(refs["User"])(locator="NotListed", filename="NotListed.sqltable", digest="x"))
    c._token = "expired"
    assert c.scan(refs["User"])[0] and instance.tokens_issued == 2


def test_hosts_and_fields_are_checked(instance):
    for good in ("https://api4.successfactors.com/", "https://api2.successfactors.eu",
                 "https://api.sapsf.com", "https://api17.sapsf.eu", "https://api15.sapsf.cn"):
        assert check_api_url(good) == good.rstrip("/")
    for bad, code in (("http://api4.successfactors.com", "successfactors_endpoint_not_https"),
                      ("https://successfactors.com.evil.example", "successfactors_host_unexpected"),
                      ("https://evil-successfactors.com", "successfactors_host_unexpected"),
                      ("https://api4.successfactors.com/odata/v2", "successfactors_host_unexpected"),
                      ("https://api4.successfactors.com:8443", "successfactors_host_unexpected")):
        with pytest.raises(SourceError, match=code):
            check_api_url(bad)
    with pytest.raises(SourceError, match="successfactors_auth_method_invalid"):  # both
        SuccessFactorsConnector(**source(instance), username="u", password_secret="/p")
    with pytest.raises(SourceError, match="successfactors_auth_method_invalid"):  # neither
        SuccessFactorsConnector(api_url="https://api4.successfactors.com", company_id=COMPANY)
    with pytest.raises(SourceError, match="successfactors_company_invalid"):
        connector(instance, company_id="a b")
    with pytest.raises(SourceError, match="successfactors_entity_invalid"):
        connector(instance, entities=["User?$expand=x"])
    assert successfactors.DEFAULT_ENTITIES[0] == "User" and len(successfactors.DEFAULT_ENTITIES) == 10


@pytest.mark.parametrize("field, value", [
    ("api_url", "https://api4.example.com"), ("company_id", "a/b"), ("entities", ["bad name"]),
    ("entities", []), ("private_key_secret", None), ("username", "x"), ("mode", "everything"),
])
def test_bad_job_fields_are_refused(instance, field, value):
    with pytest.raises(ValueError):
        Job.model_validate({"version": 1, "name": "sf", "source": {
            "kind": "successfactors", **source(instance), field: value}})


def test_the_saved_form_has_two_sign_in_methods():
    fields = {"api_url": "https://api4.successfactors.com", "company_id": COMPANY,
              "client_id": API_KEY, "user_id": API_USER, "auth_method": "saml_bearer"}
    form, credentials = saved.parse("successfactors", fields, {"private_key": PEM})
    source_fields, secret_fields = saved._source("successfactors", form, credentials)
    assert source_fields == {"kind": "successfactors", "api_url": "https://api4.successfactors.com",
                             "company_id": COMPANY, "entities": successfactors.DEFAULT_ENTITIES,
                             "as_of_date": None, "from_date": None, "to_date": None,
                             "filter_parent_date": False,
                             "mode": "sampled", "sample_rows": 1000, "client_id": API_KEY,
                             "user_id": API_USER}
    assert secret_fields == {"private_key_secret": PEM}
    history_form, history_credentials = saved.parse("successfactors", {
        **fields, "from_date": "2024-01-01", "to_date": "2024-12-31"},
        {"private_key": PEM})
    history_source, _ = saved._source("successfactors", history_form, history_credentials)
    assert history_source["from_date"] == "2024-01-01"
    assert history_source["to_date"] == "2024-12-31"
    with pytest.raises(saved.SavedSourceError, match="source_settings_invalid"):
        saved.parse("successfactors", {**fields, "as_of_date": "2024-01-01",
                                       "from_date": "2024-01-01", "to_date": "2024-12-31"},
                    {"private_key": PEM})
    form, credentials = saved.parse("successfactors", {
        "api_url": "https://api4.successfactors.com", "company_id": COMPANY, "username": BASIC_USER,
        "entities": ["User"], "auth_method": "basic"}, {"password": PASSWORD})
    source_fields, secret_fields = saved._source("successfactors", form, credentials)
    assert source_fields["username"] == BASIC_USER and "client_id" not in source_fields
    assert secret_fields == {"password_secret": PASSWORD}
    Job.model_validate({"version": 1, "name": "sf", "source": {**source_fields, "password_secret": "/x"}})
    assert saved.bound_fields("successfactors") == {"api_url", "company_id", "client_id", "user_id", "username"}
    assert saved.hosts_of("successfactors", form) == ["api4.successfactors.com"]
    assert [m.id for m in saved.METHODS["successfactors"]] == ["saml_bearer", "basic"]
    for bad in ({"api_url": "https://api4.example.com"}, {"user_id": None}, {"entities": ["a b"]}):
        with pytest.raises(saved.SavedSourceError):
            saved.parse("successfactors", {**fields, **bad}, {"private_key": PEM})
    with pytest.raises(saved.SavedSourceError):
        saved.parse("successfactors", fields, {"password": PASSWORD})


# gap T103: Test Connection, then runs: findings in the entities, read again on every run; no
# value, key, password or token is stored.
@pytest.mark.parametrize("sign_in", ["saml", "basic"])
def test_a_successfactors_job(instance, tmp_path, sign_in, monkeypatch):
    # sap R6: force the full PerEmail entity through page parts and the production runner path.
    monkeypatch.setattr(odata, "MAX_CELLS", 10)
    fields = source(instance) if sign_in == "saml" else basic(instance)
    fields["mode"] = "full"
    job = Job.model_validate({"version": 1, "name": "sf", "source": {"kind": "successfactors", **fields}})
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
        source_id = store.ensure_source(job.name, "successfactors")
        emails = {f.asset_id for f in store.findings_for_source(source_id) if f.entity == "EMAIL"}
        assert len(emails) == 2  # User and PerEmail
        second = run()
        assert second.summary["assets"].get("skipped_unchanged", 0) == 0
        with store.engine.connect() as conn:
            stored = repr([conn.execute(sa.select(t)).all() for t in store_mod.metadata.sorted_tables])
        for kept_out in ("x.person@example.com", "emp0.person@example.com", KEY_BODY, PASSWORD, TOKEN):
            assert kept_out not in stored
    finally:
        store.close()
