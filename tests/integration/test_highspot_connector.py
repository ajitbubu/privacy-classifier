"""Highspot connector (gap T100) against a local fake of the REST API v1.0, built to the shapes a
working open-source client uses (HTTP Basic, lists under "collection" paged by start/limit,
item details, item content), over invented content. Synthetic data only."""

import base64
import json
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
import sqlalchemy as sa

from pii_app.audit.keys import load_keyring
from pii_app.connectors import highspot
from pii_app.connectors.base import AssetReadError, SourceError
from pii_app.connectors.highspot import HighspotConnector
from pii_app.jobs import saved
from pii_app.jobs.jobs import Job, RunnerConfig, build_connector, probe_source, run_job
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

KEY, SECRET = "hs-key-1", "hs-s3cret"
BASIC = "Basic " + base64.b64encode(f"{KEY}:{SECRET}".encode()).decode()


def _item(item_id, name, *, kind="Document", download=True, updated="2026-11-01T10:00:00+00:00"):
    return {"id": item_id, "title": f"Item {item_id}", "content_name": name, "content_type": kind,
            "can_download": download, "date_updated": updated}


class Instance:
    """The fake Highspot instance: spots, their items, item content, and failure switches."""

    def __init__(self):
        self.spots = [{"id": "S1", "title": "Sales Decks"}, {"id": "S2", "title": "Legal"},
                      {"id": "bad id", "title": "Odd"}]
        self.items = {
            "I1": _item("I1", "case-study.txt"),
            "I2": _item("I2", "pricing.md"),
            "I3": _item("I3", "", kind="WebLink"),
            "I4": _item("I4", "contract.txt", download=False),
            "I5": _item("I5", "intro.mp4"),
            "I6": _item("I6", "brief.txt"),
        }
        self.in_spot = {"S1": ["I1", "I2", "I3", "I4", "I5", "I6"], "S2": ["I1"]}
        self.brief = {"I2"}  # listed without its details: the client asks for them
        self.content = {"I1": b"Customer contact: case.person@example.com\n",
                        "I2": b"Prices for buyer.person@example.org\n",
                        "I6": b"Brief for brief.person@example.com\n"}
        self.redirected = {"I6"}  # its content is served from storage, by a redirect
        self.paths: list[str] = []
        self.storage_auth: list[str | None] = []
        self.status_for: dict[str, tuple[int, bytes]] = {}
        self.ignore_start = self.wrong_shape = self.foreign_redirect = False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, code, data, kind="application/json", headers=None):
                self.send_response(code)
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _json(self, body):
                self._send(200, json.dumps(body).encode())

            def do_GET(self):
                parts = urlsplit(self.path)
                outer.paths.append(self.path)
                if parts.path.startswith("/storage/"):
                    outer.storage_auth.append(self.headers.get("Authorization"))
                    return self._send(200, outer.content[parts.path.split("/")[2]], "application/octet-stream")
                if self.headers.get("Authorization") != BASIC:
                    return self._send(401, b'{"message": "Unauthorized"}')
                for prefix, (status, body) in outer.status_for.items():
                    if parts.path.startswith(prefix):
                        return self._send(status, body, "text/plain")
                query = {k: v[0] for k, v in parse_qs(parts.query).items()}
                if parts.path == "/v1.0/spots":
                    assert query["right"] == "view"
                    return self._json(outer.page(outer.spots, query))
                if parts.path == "/v1.0/items":
                    listed = [({"id": i} if i in outer.brief else outer.items[i])
                              for i in outer.in_spot.get(query["spot"], [])]
                    return self._json(outer.page(listed, query))
                match = re.fullmatch(r"/v1\.0/items/(\w+)(/content)?", parts.path)
                if not match or match.group(1) not in outer.items:
                    return self._send(404, b'{"message": "Not found"}')
                item_id, content = match.groups()
                if not content:
                    return self._json(outer.items[item_id])
                if item_id in outer.redirected:
                    host = "http://evil.example" if outer.foreign_redirect else f"http://127.0.0.1:{outer.port}"
                    return self._send(302, b"", headers={"Location": f"{host}/storage/{item_id}"})
                return self._send(200, outer.content[item_id], "application/octet-stream")

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def page(self, entries, query):
        if self.wrong_shape:
            return {"items": entries}
        start = 0 if self.ignore_start else int(query["start"])
        return {"collection": entries[start:start + int(query["limit"])]}

    def close(self):
        self.server.shutdown()


@pytest.fixture
def instance(tmp_path):
    fake = Instance()
    secret = tmp_path / "highspot.secret"
    secret.write_text(SECRET + "\n")
    fake.secret = str(secret)
    yield fake
    fake.close()


def source(instance, **kw):
    return {"api_url": f"http://127.0.0.1:{instance.port}/v1.0", "client_key": KEY,
            "client_secret_secret": instance.secret, **kw}


def connector(instance, **kw):
    return HighspotConnector(**source(instance, **kw), sleep=lambda s: None)


# gap T100: the downloadable files of the spots the API user may view, each item once; an
# item's details asked for only when the list leaves them out; links, items the user may not
# download and types the extractors cannot read are counted, not listed; ids, never titles.
def test_lists_the_downloadable_files_of_the_selected_spots(instance):
    c = connector(instance)
    refs = list(c.list_assets())
    assert [r.locator for r in refs] == [
        "spots/S1/I1/case-study.txt", "spots/S1/I2/pricing.md", "spots/S1/I6/brief.txt"]
    assert refs[0].digest == "I1:2026-11-01T10:00:00+00:00" and refs[0].metadata["modified_ms"]
    details = [p for p in instance.paths if re.fullmatch(r"/v1\.0/items/\w+", p)]
    assert details == ["/v1.0/items/I2"]
    assert (c.stats["items_without_file"], c.stats["items_not_downloadable"], c.stats["spots"]) == (1, 1, 2)
    assert not any("Sales" in r.locator for r in refs)
    legal = connector(instance, include=["LEGAL"])
    assert [r.locator for r in legal.list_assets()] == ["spots/S2/I1/case-study.txt"]


# gap T100: lists page by start/limit; a server that ignores start stops at the repeat.
def test_lists_follow_pages_and_stop_on_a_repeat(instance, monkeypatch):
    monkeypatch.setattr(highspot, "PAGE", 2)
    assert len(list(connector(instance).list_assets())) == 3
    starts = [parse_qs(urlsplit(p).query)["start"] for p in instance.paths if p.startswith("/v1.0/items?")]
    assert starts[:3] == [["0"], ["2"], ["4"]]
    instance.ignore_start = True
    instance.paths.clear()
    assert len(list(connector(instance).list_assets())) == 2  # the first page (I1, I2), once
    assert len([p for p in instance.paths if p.startswith("/v1.0/items?spot=S1")]) == 2  # then stops


# gap T100: content from the API with the credentials; a redirect to storage followed once,
# without them; never to plain http elsewhere.
def test_content_and_its_redirect_to_storage(instance):
    c = connector(instance)
    refs = {r.locator: r for r in c.list_assets()}
    assert c.read(refs["spots/S1/I1/case-study.txt"]) == instance.content["I1"]
    assert c.read(refs["spots/S1/I6/brief.txt"]) == instance.content["I6"]
    assert instance.storage_auth == [None]
    instance.foreign_redirect = True
    with pytest.raises(AssetReadError, match="read_failed"):
        c.read(refs["spots/S1/I6/brief.txt"])


@pytest.mark.parametrize("break_it, code", [
    (lambda i: setattr(i, "secret", i.secret + ".missing"), "highspot_secret_unreadable"),
    (lambda i: i.status_for.update({"/v1.0/spots": (403, b"API access is not licensed")}), "highspot_forbidden"),
    (lambda i: i.status_for.update({"/v1.0/spots": (500, b"oops")}), "highspot_list_failed"),
    (lambda i: setattr(i, "wrong_shape", True), "highspot_list_failed"),
])
def test_source_failures_have_fixed_codes(instance, break_it, code):
    break_it(instance)
    with pytest.raises(SourceError) as error:
        list(connector(instance).list_assets())
    assert error.value.code == code and SECRET not in str(error.value)


def test_wrong_credentials_hosts_and_plain_http_are_refused(instance, tmp_path):
    wrong = tmp_path / "wrong"
    wrong.write_text("nope")
    with pytest.raises(SourceError, match="highspot_auth_failed"):
        list(connector(instance, client_secret_secret=str(wrong)).list_assets())
    with pytest.raises(SourceError, match="highspot_unreachable"):
        list(HighspotConnector(api_url="http://127.0.0.1:9/v1.0", client_key=KEY,
                               client_secret_secret=instance.secret, sleep=lambda s: None).list_assets())
    with pytest.raises(SourceError, match="highspot_host_unexpected"):
        HighspotConnector(api_url="https://api.evil.example/v1.0", client_key=KEY, client_secret_secret="x")
    with pytest.raises(SourceError, match="highspot_endpoint_not_https"):
        HighspotConnector(api_url="http://api-su2.highspot.com/v1.0", client_key=KEY, client_secret_secret="x")
    assert highspot.check_api_url("https://api-su2.highspot.com/v1.0/") == "https://api-su2.highspot.com/v1.0"


# gap T100: one item's failure is that asset's.
def test_item_failures_are_the_assets(instance, monkeypatch):
    c = connector(instance)
    refs = {r.locator: r for r in c.list_assets()}
    instance.status_for = {"/v1.0/items/I1/content": (403, b"not allowed")}
    with pytest.raises(AssetReadError, match="permission_denied"):
        c.read(refs["spots/S1/I1/case-study.txt"])
    instance.status_for = {"/v1.0/items/I1/content": (404, b"gone")}
    with pytest.raises(AssetReadError, match="asset_vanished"):
        c.read(refs["spots/S1/I1/case-study.txt"])
    instance.status_for = {}
    monkeypatch.setattr(highspot, "MAX_BYTES", 5)
    with pytest.raises(AssetReadError, match="file_size_limit"):
        c.read(refs["spots/S1/I1/case-study.txt"])


@pytest.mark.parametrize("field, value", [
    ("api_url", "http://api-su2.highspot.com/v1.0"), ("api_url", "https://api.evil.example/v1.0"),
    ("client_key", ""), ("client_secret_secret", None),
])
def test_bad_job_fields_are_refused(instance, field, value):
    with pytest.raises(ValueError):
        Job.model_validate({"version": 1, "name": "content", "source": {
            "kind": "highspot", **source(instance), field: value}})


def test_the_saved_form_is_the_api_url_key_and_secret():
    fields = {"api_url": "https://api-su2.highspot.com/v1.0", "client_key": KEY, "include": ["Sales*"]}
    form, credentials = saved.parse("highspot", fields, {"client_secret": SECRET})
    source_fields, secret_fields = saved._source("highspot", form, credentials)
    assert source_fields == {"kind": "highspot", **fields, "exclude": []}
    assert secret_fields == {"client_secret_secret": SECRET}
    assert saved.bound_fields("highspot") == {"api_url", "client_key"}
    assert saved.hosts_of("highspot", form) == ["api-su2.highspot.com"]
    with pytest.raises(saved.SavedSourceError):
        saved.parse("highspot", {**fields, "api_url": "https://api.evil.example/v1.0"},
                    {"client_secret": SECRET})


# gap T100: Test Connection, then runs: findings in the files, unchanged items skipped, an
# updated item read again; no spot title or value stored.
def test_a_highspot_job_skips_unchanged_items(instance, tmp_path):
    job = Job.model_validate({"version": 1, "name": "content", "source": {
        "kind": "highspot", **source(instance)}})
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
        source_id = store.ensure_source(job.name, "highspot")
        assert len({f.asset_id for f in store.findings_for_source(source_id) if f.entity == "EMAIL"}) == 3
        instance.items["I2"]["date_updated"] = "2026-11-20T10:00:00+00:00"
        second = run()
        assert second.summary["assets"] == {"skipped_unchanged": 2, "scanned": 1}
        with store.engine.connect() as conn:
            stored = repr([conn.execute(sa.select(t)).all() for t in store_mod.metadata.sorted_tables])
        for kept_out in ("Sales Decks", "case.person@example.com", SECRET):
            assert kept_out not in stored
    finally:
        store.close()
