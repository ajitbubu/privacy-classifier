"""HubSpot connector (gap T97) against a local fake of the CRM v3 API: object listing, the
properties, schemas, search and batch-read endpoints, over invented records, with scopes per
object and switches for failures. Synthetic data only."""

import json
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from pii_app.audit.keys import load_keyring
from pii_app.connectors import hubspot
from pii_app.connectors.base import AssetReadError, SourceError
from pii_app.connectors.hubspot import HubSpotConnector
from pii_app.jobs.jobs import Job, RunnerConfig, build_connector, probe_source, run_job
from pii_app.pipeline import Pipeline
from pii_app.schema import ScanError
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

TOKEN = "pat-na1-" + "x" * 24
PAGE = 2  # the fake's page size, so every read follows pages


def _props(*names):
    return [{"name": n, "type": "datetime" if n.endswith("date") else "string"} for n in names]


def _contact(n):
    # created months 1..6 ascending; last modified months descending
    return {"id": str(100 + n), "properties": {
        "hs_object_id": str(100 + n), "firstname": f"Person{n}", "email": f"person{n}@example.com",
        "phone": f"+1 555 010 {n:04d}", "createdate": f"2026-0{n}-01T00:00:00Z",
        "lastmodifieddate": f"2026-0{7 - n}-15T00:00:00Z"}}


class Portal:
    """The fake account: objects, their properties and records, the token's scopes, and
    switches for failures."""

    def __init__(self):
        self.objects = {
            "contacts": (_props("hs_object_id", "firstname", "email", "phone", "createdate",
                                "lastmodifieddate") + [{"name": "old_field", "type": "string",
                                                        "archived": True},
                                                       {"name": "bad name", "type": "string"}],
                         [_contact(n) for n in range(1, 7)]),
            "companies": (_props("hs_object_id", "name", "domain", "createdate", "hs_lastmodifieddate"),
                          [{"id": "201", "properties": {"hs_object_id": "201", "name": "Acme",
                                                        "domain": "acme.example",
                                                        "createdate": "2025-01-01T00:00:00Z",
                                                        "hs_lastmodifieddate": "2026-01-01T00:00:00Z"}}]),
            "notes": (_props("hs_object_id", "hs_note_body"),
                      [{"id": str(300 + n), "properties": {
                          "hs_object_id": str(300 + n),
                          "hs_note_body": f"Call back note{n}@example.org"}} for n in range(3)]),
            "p123_pets": (_props("hs_object_id", "pet_name"), []),
        }
        self.custom = ["p123_pets", "bad-name"]
        # the token's scopes: every object above; deals, tickets, emails... are not permitted
        self.permitted = set(self.objects)
        self.calls: list[tuple[str, str, dict]] = []  # (method, path, body)
        self.throttle_once = self.schemas_forbidden = False
        self.status_for: dict[str, int] = {}  # path prefix -> forced status
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _json(self, code, body, headers=None):
                data = json.dumps(body).encode()
                self.send_response(code)
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _answer(self, method):
                parts = urlsplit(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else {}
                outer.calls.append((method, parts.path, body))
                if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                    return self._json(401, {"category": "INVALID_AUTHENTICATION"})
                if outer.throttle_once:
                    outer.throttle_once = False
                    return self._json(429, {"category": "RATE_LIMITS"}, {"Retry-After": "2"})
                for prefix, status in outer.status_for.items():
                    if parts.path.startswith(prefix):
                        return self._json(status, {"category": "X"})
                if parts.path == "/crm/v3/schemas":
                    if outer.schemas_forbidden:
                        return self._json(403, {"category": "MISSING_SCOPES"})
                    return self._json(200, {"results": [{"fullyQualifiedName": n, "objectTypeId": "2-1"}
                                                        for n in outer.custom]})
                match = re.fullmatch(r"/crm/v3/(objects|properties)/(\w+)(/search|/batch/read)?",
                                     parts.path)
                if not match:
                    return self._json(404, {"category": "OBJECT_NOT_FOUND"})
                family, name, action = match.groups()
                if name not in outer.permitted:
                    return self._json(403, {"category": "MISSING_SCOPES"})
                if name not in outer.objects:
                    return self._json(404, {"category": "OBJECT_NOT_FOUND"})
                properties, records = outer.objects[name]
                if family == "properties":
                    return self._json(200, {"results": properties})
                if action == "/search":
                    return self._json(200, outer.search(records, body))
                if action == "/batch/read":
                    held = {r["id"]: r for r in records}
                    found = [outer.only(held[i["id"]], body["properties"]) for i in body["inputs"]
                             if i["id"] in held]
                    return self._json(200, {"status": "COMPLETE", "results": found[::-1]})
                query = parse_qs(parts.query)
                start = int(query.get("after", ["0"])[0])
                size = min(int(query["limit"][0]), PAGE)
                page = {"results": [{"id": r["id"], "properties": {}} for r in records[start:start + size]]}
                if start + size < len(records):
                    page["paging"] = {"next": {"after": str(start + size)}}
                return self._json(200, page)

            def do_GET(self):
                self._answer("GET")

            def do_POST(self):
                self._answer("POST")

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @staticmethod
    def only(record, properties):
        return {"id": record["id"], "properties": {p: record["properties"].get(p) for p in properties}}

    def search(self, records, body):
        records = list(records)
        for sort in body.get("sorts", []):
            records.sort(key=lambda r: r["properties"].get(sort["propertyName"]) or "",
                         reverse=sort["direction"] == "DESCENDING")
        start = int(body.get("after", 0))
        size = min(body["limit"], PAGE)
        page = {"total": len(records),
                "results": [self.only(r, body["properties"]) for r in records[start:start + size]]}
        if start + size < len(records):
            page["paging"] = {"next": {"after": str(start + size)}}
        return page

    def searches(self, name):
        return [body for method, path, body in self.calls
                if path == f"/crm/v3/objects/{name}/search" and "sorts" in body]

    def close(self):
        self.server.shutdown()


@pytest.fixture
def portal(tmp_path):
    fake = Portal()
    secret = tmp_path / "hubspot.token"
    secret.write_text(TOKEN + "\n")
    fake.secret = str(secret)
    yield fake
    fake.close()


def source(portal, **kw):
    return {"access_token_secret": portal.secret, "api_url": f"http://127.0.0.1:{portal.port}", **kw}


def connector(portal, **kw):
    return HubSpotConnector(**source(portal, **kw), sleep=lambda s: None)


def text(documents):
    return "\n".join(segment.text for document in documents for segment in document.segments)


# gap T97: the default selection lists the standard objects the token may read, then custom
# objects by fully qualified name; objects without a scope are not listed but counted;
# patterns ignore case; throttling is waited out.
def test_lists_the_objects_the_token_may_read(portal):
    portal.throttle_once = True
    waits = []
    c = HubSpotConnector(**source(portal), sleep=waits.append)
    refs = list(c.list_assets())
    assert [r.locator for r in refs] == ["contacts", "companies", "notes", "p123_pets"]
    assert refs[0].filename == "contacts.sqltable" and refs[0].digest == "hubspot:sampled"
    assert c.stats["objects_not_permitted"] == 6  # deals, tickets, emails, calls, meetings, tasks
    assert waits == [2.0] and c.stats["throttled_retries"] == 1
    picked = connector(portal, include=["CONTACTS", "p*_*"], exclude=["*pets"])
    assert [r.locator for r in picked.list_assets()] == ["contacts"]


# gap T97: without the schemas scope custom objects are not listed, and the source still works;
# a token that can read none of the selected objects fails the source, never an empty scan.
def test_scopes_decide_what_is_listed(portal):
    portal.schemas_forbidden = True
    c = connector(portal)
    assert [r.locator for r in c.list_assets()] == ["contacts", "companies", "notes"]
    assert c.stats["custom_objects_unavailable"] == 1
    portal.permitted = set()
    with pytest.raises(SourceError) as error:
        list(connector(portal).list_assets())
    assert error.value.code == "hubspot_forbidden"


# gap T97: a sample is the newest records by last modified date, then the oldest by created
# date, each once (as Salesforce's); archived and malformed property names are never asked for.
def test_a_sample_is_the_newest_and_the_oldest_records(portal):
    c = connector(portal, sample_rows=3)
    ref = next(r for r in c.list_assets() if r.locator == "contacts")
    documents, coverage, extra = c.scan(ref)
    assert coverage == "sampled:3/6"
    assert extra["rows_read"] == 3 and extra["rows_total"] == 6
    found = set(re.findall(r"person\d@example\.com", text(documents)))
    # newest modified is person1; then the oldest created: person1, person2, person3
    assert found == {"person1@example.com", "person2@example.com", "person3@example.com"}
    first, second = portal.searches("contacts")[0], portal.searches("contacts")[-1]
    assert first["sorts"] == [{"propertyName": "lastmodifieddate", "direction": "DESCENDING"}]
    assert first["limit"] == 1
    assert second["sorts"] == [{"propertyName": "createdate", "direction": "ASCENDING"}]
    assert first["properties"] == ["hs_object_id", "firstname", "email", "phone", "createdate",
                                   "lastmodifieddate"]
    assert "email" in extra["column_profile"] and "old_field" not in extra["column_names"]


# gap T97: the search API pages through at most SEARCH_LIMIT results: a sample asks no more.
def test_a_sample_never_asks_past_the_search_limit(portal, monkeypatch):
    monkeypatch.setattr(hubspot, "SEARCH_LIMIT", 1)
    c = connector(portal, sample_rows=4)
    ref = next(r for r in c.list_assets() if r.locator == "contacts")
    _, coverage, _ = c.scan(ref)
    assert [body["limit"] for body in portal.searches("contacts")] == [1, 1]
    assert coverage == "sampled:1/6"  # the newest and the oldest are both person1: kept once


# gap T97: a full read lists every record's id, page by page, and reads their properties in
# batches, keeping the listing's order; companies sort by hs_lastmodifieddate.
def test_a_full_read_follows_every_page(portal):
    c = connector(portal, mode="full")
    refs = {r.locator: r for r in c.list_assets()}
    documents, coverage, extra = c.scan(refs["contacts"])
    assert coverage == "full" and extra["rows_read"] == 6
    assert len(set(re.findall(r"person\d@example\.com", text(documents)))) == 6
    reads = [body for method, path, body in portal.calls if path.endswith("/batch/read")]
    assert [[i["id"] for i in body["inputs"]] for body in reads] == [
        ["101", "102"], ["103", "104"], ["105", "106"]]
    assert "note2@example.org" in text(c.scan(refs["notes"])[0])
    assert c.scan(refs["p123_pets"])[1] == "full"  # no records: nothing to read
    small = connector(portal, sample_rows=5)  # a sample larger than the object reads it all
    assert small.scan(refs["companies"])[1] == "full"


def test_metadata_only_reads_no_record(portal):
    c = connector(portal, mode="metadata_only")
    ref = next(r for r in c.list_assets() if r.locator == "contacts")
    portal.calls.clear()
    documents, coverage, extra = c.scan(ref)
    assert (documents, coverage) == ([], "metadata_only")
    assert {"column": "email", "entity": "EMAIL"} in extra["name_based_candidates"]
    assert [path for _, path, _ in portal.calls] == ["/crm/v3/properties/contacts"]


@pytest.mark.parametrize("break_it, code", [
    (lambda p: p.status_for.update({"/crm/v3/objects/contacts": 401}), "hubspot_auth_failed"),
    (lambda p: setattr(p, "secret", p.secret + ".missing"), "hubspot_secret_unreadable"),
    (lambda p: p.status_for.update({"/crm/v3/objects/contacts": 500}), "hubspot_list_failed"),
    (lambda p: p.status_for.update({"/crm/v3/schemas": 500}), "hubspot_list_failed"),
])
def test_source_failures_have_fixed_codes(portal, break_it, code):
    break_it(portal)
    with pytest.raises(SourceError) as error:
        list(connector(portal).list_assets())
    assert error.value.code == code
    assert TOKEN not in str(error.value)


def test_a_wrong_token_unreachable_api_and_plain_http_are_refused(portal, tmp_path):
    wrong = tmp_path / "wrong.token"
    wrong.write_text("pat-na1-wrong")
    with pytest.raises(SourceError, match="hubspot_auth_failed"):
        list(connector(portal, access_token_secret=str(wrong)).list_assets())
    with pytest.raises(SourceError, match="hubspot_unreachable"):
        list(HubSpotConnector(access_token_secret=portal.secret, api_url="http://127.0.0.1:9",
                              sleep=lambda s: None).list_assets())
    with pytest.raises(SourceError, match="hubspot_endpoint_not_https"):
        HubSpotConnector(access_token_secret=portal.secret, api_url="http://api.hubapi.com")


# gap T97: one object's failure is that asset's, with the codes SQL tables use; a token that
# stops working mid-run fails the source.
def test_object_failures_are_the_assets(portal, monkeypatch):
    c = connector(portal)
    refs = {r.locator: r for r in c.list_assets()}
    portal.status_for = {"/crm/v3/properties/notes": 404}
    with pytest.raises(AssetReadError, match="asset_vanished"):
        c.scan(refs["notes"])
    portal.status_for = {"/crm/v3/objects/notes/search": 403}
    with pytest.raises(AssetReadError, match="permission_denied"):
        c.scan(refs["notes"])
    portal.status_for = {"/crm/v3/objects/notes/search": 401}
    with pytest.raises(SourceError, match="hubspot_auth_failed"):
        c.scan(refs["notes"])
    portal.status_for = {}
    monkeypatch.setattr(hubspot, "MAX_CELLS", 5)
    with pytest.raises(ScanError, match="sql_table_too_large"):
        c.scan(refs["notes"])
    with pytest.raises(AssetReadError, match="sql_tables_are_read_as_rows"):
        c.read(refs["notes"])
    bad = refs["notes"].__class__(locator="../x", filename="x", digest="d")
    with pytest.raises(AssetReadError, match="sql_table_unreadable"):
        c.scan(bad)


@pytest.mark.parametrize("field, value", [
    ("api_url", "http://api.hubapi.com"), ("mode", "everything"), ("sample_rows", 0),
    ("access_token_secret", None),
])
def test_bad_job_fields_are_refused(portal, field, value):
    with pytest.raises(ValueError):
        Job.model_validate({"version": 1, "name": "crm", "source": {
            "kind": "hubspot", **source(portal), field: value}})


# gap T97: Test Connection lists the objects and reads the first one.
def test_test_connection_reads_the_first_object(portal):
    job = Job.model_validate({"version": 1, "name": "crm", "source": {
        "kind": "hubspot", **source(portal)}})
    assert job.source.include == hubspot.DEFAULT_INCLUDE
    assert probe_source(build_connector(job, None)) == {
        "status": "ok", "assets": 4, "more": False, "first_asset_read": "ok"}


# gap T97: a whole run: findings under the property's path, the column classifier, records
# read again on the next run, and a new property reported as schema drift.
def test_a_hubspot_job_runs_like_a_sql_job(portal, tmp_path):
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    store_url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(store_url)
    store = Store(store_url)
    keyring = load_keyring(str(ring))
    job = Job.model_validate({"version": 1, "name": "crm", "source": {
        "kind": "hubspot", **source(portal), "include": ["contacts"]}})
    assert isinstance(build_connector(job, keyring), HubSpotConnector)
    config = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)
    settings = Settings(provider="none", ocr=False)
    try:
        outcome = run_job(job, store=store, pipeline=Pipeline(), keyring=keyring,
                          settings=settings, config=config)
        assert outcome.status == "completed", outcome.summary
        source_id = store.ensure_source(job.name, "hubspot")
        [contacts] = store.assets_for_source(source_id)
        assert contacts.locator == "contacts" and contacts.coverage == "full"
        assert contacts.asset_metadata["column_labels"]["email"] == ["EMAIL"]
        findings = store.findings_for_source(source_id)
        assert {f.structural_path for f in findings if f.entity == "EMAIL"} == {"sql/email"}

        portal.objects["contacts"][0].append({"name": "mobilephone", "type": "string"})
        outcome = run_job(job, store=store, pipeline=Pipeline(), keyring=keyring,
                          settings=settings, config=config)
        assert outcome.summary["assets"].get("scanned") == 1  # records are read every run
        assert outcome.summary["schema_drift"]["tables_changed"] == 1
    finally:
        store.close()
