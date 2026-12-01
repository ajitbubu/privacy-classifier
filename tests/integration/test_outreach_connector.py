"""Outreach connector (gap T98) against a local fake of the token endpoint and the REST API v2
(JSON:API pages with links.next, sort, meta.count), over invented records. Each refresh issues
a new refresh token and ends the old one, as Outreach does. Synthetic data only."""

import json
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from pii_app.audit.keys import load_keyring
from pii_app.connectors import outreach
from pii_app.connectors.base import (
    AssetReadError,
    AssetRef,
    SourceError,
    memory_secret,
    secrets_in_memory,
)
from pii_app.connectors.outreach import OutreachConnector
from pii_app.jobs import oauth, saved
from pii_app.jobs.jobs import Job, RunnerConfig, build_connector, probe_source, run_job
from pii_app.pipeline import Pipeline
from pii_app.schema import ScanError
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

CALLBACK = "http://localhost:5173/oauth/callback"
PAGE = 2  # the fake's largest page, so every read follows links.next


def _prospect(n):
    # created months 1..6 ascending; updated months descending
    return {"type": "prospect", "id": 500 + n, "attributes": {
        "firstName": f"Person{n}", "emails": [f"person{n}@example.com"],
        "createdAt": f"2026-0{n}-01T00:00:00.000Z", "updatedAt": f"2026-0{7 - n}-15T00:00:00.000Z"},
        "relationships": {"account": {"data": {"type": "account", "id": 9}}}}


class Org:
    """The fake Outreach: records per resource, the token's scopes, rotating refresh tokens."""

    def __init__(self):
        self.records = {
            "prospects": [_prospect(n) for n in range(1, 7)],
            "mailings": [{"type": "mailing", "id": 700 + n, "attributes": {
                "subject": "Hello", "bodyText": f"Reply to mail{n}@example.org",
                "createdAt": "2026-01-01T00:00:00.000Z", "updatedAt": "2026-01-02T00:00:00.000Z"}}
                for n in range(3)],
            "users": [],
        }
        self.permitted = set(self.records)
        self.refresh = "rt-1"  # the one refresh token that works now
        self.access = None
        self.grants: list[dict] = []
        self.paths: list[str] = []
        self.omit_count = self.foreign_next = self.expire_next = False
        self.status_for: dict[str, int] = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _json(self, code, body):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):  # the token endpoint
                body = {k: v[0] for k, v in parse_qs(
                    self.rfile.read(int(self.headers["Content-Length"])).decode()).items()}
                outer.grants.append(body)
                if (self.path != "/oauth/token" or body.get("client_secret") != "s3cret"
                        or body.get("refresh_token") != outer.refresh):
                    return self._json(401, {"error": "invalid_grant"})
                n = int(outer.refresh.split("-")[1]) + 1
                outer.refresh, outer.access = f"rt-{n}", f"at-{n}"  # the old one ends
                self._json(200, {"access_token": outer.access, "refresh_token": outer.refresh,
                                 "expires_in": 7200})

            def do_GET(self):
                parts = urlsplit(self.path)
                outer.paths.append(self.path)
                if self.headers.get("Authorization") != f"Bearer {outer.access}" or outer.expire_next:
                    outer.expire_next = False
                    return self._json(401, {"errors": [{"id": "unauthorized"}]})
                for prefix, status in outer.status_for.items():
                    if parts.path.startswith(prefix):
                        return self._json(status, {"errors": [{"id": "x"}]})
                match = re.fullmatch(r"/api/v2/(\w+)", parts.path)
                if not match:
                    return self._json(404, {"errors": [{"id": "notFound"}]})
                name = match.group(1)
                if name not in outer.permitted:
                    return self._json(403, {"errors": [{"id": "unauthorizedOauthScope"}]})
                query = {k: v[0] for k, v in parse_qs(parts.query).items()}
                records = list(outer.records[name])
                sort = query.get("sort")
                if sort:
                    records.sort(key=lambda r: r["attributes"][sort.lstrip("-")],
                                 reverse=sort.startswith("-"))
                start = int(query.get("page[after]", "0"))
                size = min(int(query["page[size]"]), PAGE)
                page = {"data": records[start:start + size], "links": {}}
                if query.get("count") != "false" and not outer.omit_count:
                    page["meta"] = {"count": len(records)}
                if start + size < len(records):
                    rest = {**query, "page[after]": str(start + size)}
                    host = "https://evil.example" if outer.foreign_next else f"http://127.0.0.1:{outer.port}"
                    page["links"]["next"] = f"{host}/api/v2/{name}?" + "&".join(
                        f"{k}={v}" for k, v in rest.items())
                self._json(200, page)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


@pytest.fixture
def org():
    fake = Org()
    yield fake
    fake.close()


@pytest.fixture
def held(org):
    """The client secret and the refresh token held in memory, as a saved source's are."""
    with secrets_in_memory({"client_secret_secret": "s3cret", "refresh_token_secret": "rt-1"}) as refs:
        yield refs


def source(org, held, **kw):
    return {"client_id": "app-id", "redirect_uri": CALLBACK, "api_url": f"http://127.0.0.1:{org.port}",
            **held, **kw}


def connector(org, held, **kw):
    return OutreachConnector(**source(org, held, **kw), sleep=lambda s: None)


def text(documents):
    return "\n".join(segment.text for document in documents for segment in document.segments)


# gap T98: the resources the signed-in user's token may read are listed; one without a scope is
# not listed but counted; the refresh sends the callback URL and keeps the rotated token.
def test_lists_what_the_token_may_read_and_keeps_the_rotated_token(org, held):
    c = connector(org, held)
    assert [r.locator for r in c.list_assets()] == ["prospects", "mailings", "users"]
    assert c.stats["objects_not_permitted"] == 3  # accounts, opportunities, calls
    assert org.grants[0]["redirect_uri"] == CALLBACK and org.grants[0]["grant_type"] == "refresh_token"
    assert memory_secret(held["refresh_token_secret"]) == "rt-2" == org.refresh
    assert [r.locator for r in connector(org, held, include=["PROSPECTS", "m*"],
                                         exclude=["mail*"]).list_assets()] == ["prospects"]


# gap T98: an ended access token is replaced once, with the newest refresh token.
def test_an_ended_access_token_is_replaced_with_the_newest_refresh(org, held):
    c = connector(org, held)
    refs = list(c.list_assets())
    org.expire_next = True
    c.probe(refs[0])
    assert [g["refresh_token"] for g in org.grants] == ["rt-1", "rt-2"]


def test_no_readable_resource_fails_the_source(org, held):
    org.permitted = set()
    with pytest.raises(SourceError, match="outreach_forbidden"):
        list(connector(org, held).list_assets())


# gap T98: a sample is the newest by updatedAt, then the oldest by createdAt, each once;
# relationships are not read; list attributes are scanned as their JSON text.
def test_a_sample_is_the_newest_and_the_oldest_records(org, held):
    c = connector(org, held, sample_rows=3)
    ref = next(r for r in c.list_assets() if r.locator == "prospects")
    documents, coverage, extra = c.scan(ref)
    assert coverage == "sampled:3/6" and extra["rows_read"] == 3
    found = set(re.findall(r"person\d@example\.com", text(documents)))
    assert found == {"person1@example.com", "person2@example.com", "person3@example.com"}
    sorts = [parse_qs(urlsplit(p).query).get("sort") for p in org.paths]
    assert ["-updatedAt"] in sorts and ["createdAt"] in sorts
    assert "account" not in extra["column_names"] and "emails" in extra["column_names"]


# gap T98: a full read follows links.next to the end; a link off the API is never followed.
def test_a_full_read_follows_every_page_on_the_api_only(org, held):
    c = connector(org, held, mode="full")
    refs = {r.locator: r for r in c.list_assets()}
    documents, coverage, extra = c.scan(refs["prospects"])
    assert coverage == "full" and extra["rows_read"] == 6
    assert "mail2@example.org" in text(c.scan(refs["mailings"])[0])
    assert c.scan(refs["users"])[:2] == ([], "full")  # no records: nothing to read
    org.foreign_next = True
    with pytest.raises(AssetReadError, match="sql_read_failed"):
        c.scan(refs["prospects"])


# gap T98: without meta.count the rows read are the total, marked estimated; a full read with
# no count is still refused past the cell limit, while reading.
def test_without_a_count_the_total_is_estimated(org, held, monkeypatch):
    org.omit_count = True
    c = connector(org, held, mode="full")
    ref = next(r for r in c.list_assets() if r.locator == "prospects")
    _, _, extra = c.scan(ref)
    assert extra["rows_read"] == 6
    monkeypatch.setattr(outreach, "MAX_CELLS", 5)
    with pytest.raises(ScanError, match="sql_table_too_large"):
        c.scan(ref)


def test_metadata_only_scans_no_value(org, held):
    c = connector(org, held, mode="metadata_only")
    ref = next(r for r in c.list_assets() if r.locator == "prospects")
    documents, coverage, extra = c.scan(ref)
    assert (documents, coverage) == ([], "metadata_only")
    assert {"column": "firstName", "entity": "PERSON"} in extra["name_based_candidates"]
    assert extra["column_names"] == ["createdAt", "emails", "firstName", "updatedAt"]


def test_failures_have_fixed_codes(org, held, monkeypatch):
    with secrets_in_memory({"refresh_token_secret": "rt-revoked"}) as revoked:
        with pytest.raises(SourceError) as error:
            list(connector(org, held, **revoked).list_assets())
    assert error.value.code == "outreach_auth_failed" and "s3cret" not in str(error.value)
    with pytest.raises(SourceError, match="outreach_unreachable"):
        list(OutreachConnector(client_id="c", client_secret_secret=held["client_secret_secret"],
                               refresh_token_secret=held["refresh_token_secret"],
                               redirect_uri=CALLBACK, api_url="http://127.0.0.1:9",
                               sleep=lambda s: None).list_assets())
    with pytest.raises(SourceError, match="outreach_endpoint_not_https"):
        OutreachConnector(client_id="c", client_secret_secret="x", refresh_token_secret="y",
                          redirect_uri=CALLBACK, api_url="http://api.outreach.io")
    c = connector(org, held)
    refs = {r.locator: r for r in c.list_assets()}
    org.status_for = {"/api/v2/mailings": 403}
    with pytest.raises(AssetReadError, match="permission_denied"):
        c.scan(refs["mailings"])
    org.status_for = {}
    monkeypatch.setattr(outreach, "MAX_CELLS", 5)
    with pytest.raises(ScanError, match="sql_table_too_large"):
        c.scan(refs["prospects"])
    with pytest.raises(AssetReadError, match="sql_tables_are_read_as_rows"):
        c.read(refs["prospects"])
    with pytest.raises(AssetReadError, match="sql_table_unreadable"):
        c.scan(AssetRef(locator="../x", filename="x", digest="d"))


@pytest.mark.parametrize("field, value", [
    ("api_url", "http://api.outreach.io"), ("redirect_uri", "http://example.com/oauth/callback"),
    ("client_id", ""), ("mode", "everything"), ("refresh_token_secret", None),
])
def test_bad_job_fields_are_refused(org, held, field, value):
    with pytest.raises(ValueError):
        Job.model_validate({"version": 1, "name": "seq", "source": {
            "kind": "outreach", **source(org, held), field: value}})


# gap T98: the saved form needs this app's callback URL and a sign-in's refresh token.
def test_the_saved_form_needs_a_sign_in():
    fields = {"client_id": "app-id", "redirect_uri": CALLBACK}
    form, credentials = saved.parse("outreach", fields, {"client_secret": "s", "refresh_token": "rt"})
    source, secret_fields = saved._source("outreach", form, credentials)
    assert source["redirect_uri"] == CALLBACK and "include" not in source
    assert secret_fields == {"client_secret_secret": "s", "refresh_token_secret": "rt"}
    assert saved.bound_fields("outreach") == {"client_id"}
    [method] = saved.METHODS["outreach"]
    assert method.sign_in == "outreach" and "prospects.read" in method.scopes
    with pytest.raises(saved.SavedSourceError):
        saved.parse("outreach", {**fields, "redirect_uri": "https://evil.example/elsewhere"},
                    {"client_secret": "s", "refresh_token": "rt"})


# gap T98: signing in with Outreach: its sign-in page on its own host, no prompt parameter; the
# code exchanged at its token endpoint; the name read from the API root's meta.user.
def test_signing_in_with_outreach(org, monkeypatch):
    assert oauth.sign_in_base("outreach", {}) == oauth.OUTREACH_API
    sign_ins = oauth.SignIns(sleep=lambda s: None)
    base = f"http://127.0.0.1:{org.port}"
    started = sign_ins.start(kind="outreach", actor="a", base_url=base, client_id="app-id",
                             client_secret="s3cret", redirect_uri=CALLBACK,
                             scopes=outreach.SCOPES)
    url = urlsplit(started["authorize_url"])
    query = parse_qs(url.query)
    assert url.path == "/oauth/authorize" and "prompt" not in query
    assert query["scope"] == [" ".join(outreach.SCOPES)]

    def exchange(self, request):
        if request.full_url.endswith("/oauth/token"):
            return json.dumps({"access_token": "at", "refresh_token": "rt-new"}).encode()
        assert request.full_url == f"{base}/api/v2"
        return json.dumps({"meta": {"user": {"email": "rep@example.com"}}}).encode()

    monkeypatch.setattr(oauth.Http, "send", exchange)
    assert sign_ins.finish(state=started["state"], actor="a", code="c") == {
        "done": True, "ok": True, "username": "rep@example.com"}


# gap T98: Test Connection, then a whole run: findings under the attribute's path, and the
# refresh token rotated at the run is the one the next run uses.
def test_an_outreach_job_runs_like_a_sql_job(org, held, tmp_path):
    job = Job.model_validate({"version": 1, "name": "seq", "source": {
        "kind": "outreach", **source(org, held), "include": ["prospects"]}})
    assert job.source.include == ["prospects"]
    assert Job.model_validate({"version": 1, "name": "seq", "source": {
        "kind": "outreach", **source(org, held)}}).source.include == list(outreach.RESOURCES)
    assert probe_source(build_connector(job, None)) == {
        "status": "ok", "assets": 1, "more": False, "first_asset_read": "ok"}
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    keyring = load_keyring(str(ring))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    config = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)
    try:
        for _ in range(2):
            outcome = run_job(job, store=store, pipeline=Pipeline(), keyring=keyring,
                              settings=Settings(provider="none", ocr=False), config=config)
            assert outcome.status == "completed", outcome.summary
        source_id = store.ensure_source(job.name, "outreach")
        findings = store.findings_for_source(source_id)
        assert {f.structural_path for f in findings if f.entity == "EMAIL"} == {"sql/emails"}
        assert memory_secret(held["refresh_token_secret"]) == org.refresh
    finally:
        store.close()
