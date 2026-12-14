"""SharePoint connector (gap T11) against a local fake of the Graph and token
endpoints. Synthetic data only."""

import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from pii_app.audit.keys import load_keyring
from pii_app.connectors.base import SourceError
from pii_app.connectors.sharepoint import SharePointConnector
from pii_app.jobs.jobs import Job, JobConfigError, RunnerConfig, load_job, run_job
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

SETTINGS = Settings(provider="none", ocr=False)
CONFIG = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)
TOKEN = "tok-" + "x" * 20

FILES = {
    "f1": ("staff.csv", b"name,email\nAsha,asha@example.com\n"),
    "f2": ("notes.txt", b"call 555-123-4567"),
    "f3": ("tool.exe", b"MZ"),
    "f4": ("secret.txt", b"ravi@example.com"),  # 403 on download
}


class Graph:
    def __init__(self):
        self.calls, self.throttle_once, self.auth_seen_on_download = [], True, []
        self.bad_secret = False
        self.tokens_issued, self.reject_next_get, self.foreign_next_link = 0, False, False
        self.grants: list[str] = []  # web W43c
        self.rotate_to: str | None = None  # web W43d: a new refresh token in the answer
        self.bad_json, self.no_modified = False, False
        self.cut_download = False  # gap T116: a download that breaks off
        self.throttle_content = False  # gap T117: every download asked to wait five minutes
        # gap T117 S9c: delta answers by token: {"value": [...], "next": token} or "more": token
        self.delta: dict[str, dict] = {}
        self.delta_gone = False  # the delta link expired (410 resyncRequired)
        self.items: dict[str, dict] = {}  # GET /items/{id} answers
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _json(self, code, body, headers=None):
                data = json.dumps(body).encode()
                self.send_response(code)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):  # token endpoint
                body = self.rfile.read(int(self.headers["Content-Length"])).decode()
                if outer.bad_secret or "client_secret=s3cret" not in body:
                    return self._json(401, {"error": "invalid_client"})
                outer.grants.append(parse_qs(body).get("grant_type", [""])[0])
                if "grant_type=refresh_token" in body and "refresh_token=rt-ok" not in body:
                    return self._json(400, {"error": "invalid_grant"})  # web W43c: revoked
                outer.tokens_issued += 1
                answer = {"access_token": TOKEN, "expires_in": 3599}
                if outer.rotate_to and "grant_type=refresh_token" in body:
                    answer["refresh_token"] = outer.rotate_to
                self._json(200, answer)

            def do_GET(self):
                path = urlsplit(self.path).path
                outer.calls.append(path)
                if path.startswith("/download/"):
                    outer.auth_seen_on_download.append(self.headers.get("Authorization"))
                    data = FILES[path.rsplit("/", 1)[1]][1]
                    self.send_response(200)
                    self.send_header("Content-Length",
                                     str(len(data) + (1_000 if outer.cut_download else 0)))
                    self.end_headers()
                    return self.wfile.write(data)
                if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                    return self._json(401, {})
                if outer.reject_next_get:  # the token was revoked early
                    outer.reject_next_get = False
                    return self._json(401, {})
                base = f"http://127.0.0.1:{outer.port}/v1.0"
                if path == "/v1.0/sites/contoso.sharepoint.com:/sites/HR":
                    return self._json(200, {"id": "site1"})
                # gap T60: a user's OneDrive is the same drive, found by the user
                if path == "/v1.0/users/alex%40contoso.com/drive":
                    return self._json(200, {"id": "d1", "driveType": "business"})
                if path == "/v1.0/sites/site1/drives":
                    return self._json(200, {"value": [{"name": "Documents", "id": "d1"}]})
                if path == "/v1.0/drives/d1/root/children":
                    if outer.throttle_once:
                        outer.throttle_once = False
                        return self._json(429, {}, {"Retry-After": "2"})
                    if outer.bad_json:
                        data = b"<html>not json</html>"
                        self.send_response(200)
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        return self.wfile.write(data)
                    nxt = ("https://elsewhere.example/v1.0/page2" if outer.foreign_next_link
                           else f"{base}/drives/d1/root/children/page2")
                    return self._json(200, {
                        "value": [{"id": "dirA", "name": "Payroll", "folder": {}}],
                        "@odata.nextLink": nxt})
                if path == "/v1.0/drives/d1/root/children/page2":
                    item = {"id": "f2", "name": "notes.txt", "size": 17, "eTag": "e2",
                            "lastModifiedDateTime": "2026-11-01T10:00:00Z", "file": {}}
                    if outer.no_modified:
                        del item["lastModifiedDateTime"]
                    return self._json(200, {"value": [item]})
                if path == "/v1.0/drives/d1/items/dirA/children":
                    return self._json(200, {"value": [
                        {"id": f, "name": FILES[f][0], "size": len(FILES[f][1]), "eTag": "e" + f,
                         "lastModifiedDateTime": "2026-11-01T10:00:00Z", "file": {}}
                        for f in ("f1", "f3", "f4")]})
                if path == "/v1.0/drives/d1/root":  # gap T117 S9c
                    return self._json(200, {"id": "root1", "root": {}, "folder": {}})
                if path == "/v1.0/drives/d1/root/delta":
                    token = parse_qs(urlsplit(self.path).query).get("token", [""])[0]
                    link = f"{base}/drives/d1/root/delta?token="
                    if token == "latest":
                        return self._json(200, {"value": [], "@odata.deltaLink": link + "t0"})
                    if outer.delta_gone:
                        return self._json(410, {"error": {"code": "resyncRequired"}})
                    answer = outer.delta.get(token, {"value": [], "next": token})
                    body = {"value": answer["value"]}
                    if "more" in answer:
                        body["@odata.nextLink"] = link + answer["more"]
                    else:
                        body["@odata.deltaLink"] = link + answer["next"]
                    return self._json(200, body)
                if path.startswith("/v1.0/drives/d1/items/") and path.count("/") == 5:
                    item = path.rsplit("/", 1)[1]
                    if item in outer.items:
                        return self._json(200, outer.items[item])
                    return self._json(404, {})
                if path.startswith("/v1.0/drives/d1/items/") and path.endswith("/content"):
                    item = path.split("/")[-2]
                    if outer.throttle_content:
                        return self._json(429, {}, {"Retry-After": "300"})
                    if item == "f4":
                        return self._json(403, {})
                    self.send_response(302)
                    self.send_header("Location", f"http://127.0.0.1:{outer.port}/download/{item}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return None
                return self._json(404, {})

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


@pytest.fixture
def graph(tmp_path):
    g = Graph()
    secret = tmp_path / "client.secret"
    secret.write_text("s3cret")
    g.secret = str(secret)
    yield g
    g.close()


def source(graph, **kw):
    return {"tenant_id": "t1", "client_id": "c1", "client_secret_secret": graph.secret,
            "site_hostname": "contoso.sharepoint.com", "site_path": "sites/HR",
            "graph_url": f"http://127.0.0.1:{graph.port}/v1.0",
            "authority": f"http://127.0.0.1:{graph.port}", **kw}


def test_lists_through_folders_pages_and_throttling(graph):
    waits = []
    c = SharePointConnector(**source(graph), sleep=waits.append)
    refs = list(c.list_assets())
    assert sorted(r.locator for r in refs) == ["Payroll/secret.txt", "Payroll/staff.csv", "notes.txt"]
    assert waits == [2.0] and c.stats["throttled_retries"] == 1
    assert c.stats["skipped_unsupported"] == 1


def test_download_redirect_never_carries_the_token(graph):
    c = SharePointConnector(**source(graph), sleep=lambda s: None)
    ref = next(r for r in c.list_assets() if r.locator == "Payroll/staff.csv")
    assert b"asha@example.com" in c.read(ref)
    assert graph.auth_seen_on_download == [None]


def test_bad_secret_is_an_auth_failure(graph):
    graph.bad_secret = True
    with pytest.raises(SourceError) as error:
        list(SharePointConnector(**source(graph), sleep=lambda s: None).list_assets())
    assert error.value.code == "sharepoint_auth_failed"


def test_wrong_library_name_fails_the_source(graph):
    with pytest.raises(SourceError) as error:
        list(SharePointConnector(**source(graph, drive="Nope"), sleep=lambda s: None).list_assets())
    assert error.value.code == "sharepoint_drive_missing"


def test_run_is_partial_on_a_denied_file_and_skips_by_etag(graph, tmp_path, monkeypatch):
    monkeypatch.setattr("pii_app.connectors.sharepoint.time.sleep", lambda s: None)
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    j = Job.model_validate({"version": 1, "name": "hr-site", "full_rescan_every": 1000,
                            "source": {"kind": "sharepoint", **source(graph)}})
    kwargs = dict(store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),
                  settings=SETTINGS, config=CONFIG)
    first = run_job(j, **kwargs)
    assert first.status == "partial" and first.summary["failures"] == {"permission_denied": 1}
    second = run_job(j, **kwargs)
    assert second.summary["assets"]["skipped_unchanged"] == 2
    store.close()


class Clock:
    def __init__(self):
        self.now = 1_800_000_000_000

    def __call__(self):
        return self.now


def test_a_long_retry_after_is_never_slept_and_the_next_run_reads_the_files(
        graph, tmp_path, monkeypatch):
    # gap T117: the provider's five minutes are kept for the tenant and app; the run records the
    # files throttled without asking again for each, and a run after the time reads them
    slept = []
    monkeypatch.setattr("pii_app.connectors.sharepoint.time.sleep", slept.append)
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url, clock=Clock())
    j = Job.model_validate({"version": 1, "name": "hr-site", "full_rescan_every": 1,
                            "source": {"kind": "sharepoint", **source(graph)}})
    kwargs = dict(store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),
                  settings=SETTINGS, config=CONFIG)
    assert run_job(j, **kwargs).summary["failures"] == {"permission_denied": 1}
    graph.throttle_content = True
    downloads = len([c for c in graph.calls if c.endswith("/content")])
    throttled = run_job(j, **kwargs)
    asked = len([c for c in graph.calls if c.endswith("/content")]) - downloads
    assert throttled.status == "partial" and throttled.summary["failures"] == {"throttled": 3}
    assert asked == 1 and [s for s in slept if s > 60] == []
    graph.throttle_content = False
    store.clock.now += 301_000
    assert run_job(j, **kwargs).summary["failures"] == {"permission_denied": 1}
    store.close()


def test_plain_http_endpoints_are_refused_except_localhost(tmp_path):
    path = tmp_path / "job.yaml"
    path.write_text("version: 1\nname: s\nsource: {kind: sharepoint, tenant_id: t, client_id: c, "
                    "client_secret_secret: x, site_hostname: h, graph_url: 'http://graph.example/v1.0'}\n")
    with pytest.raises(JobConfigError):
        load_job(str(path))


# --- review fixes (2026-11-16 /review of PR #2) ------------------------------------------


def no_wait(graph, **kw):
    return SharePointConnector(**source(graph, **kw), sleep=lambda s: None)


def test_next_link_to_another_host_is_refused(graph):
    graph.foreign_next_link = True
    with pytest.raises(SourceError) as error:
        list(no_wait(graph).list_assets())
    assert error.value.code == "sharepoint_list_failed"


def test_a_rejected_token_is_replaced_once(graph):
    c = no_wait(graph)
    refs = list(c.list_assets())
    graph.reject_next_get = True
    ref = next(r for r in refs if r.locator == "Payroll/staff.csv")
    assert b"asha@example.com" in c.read(ref)
    assert graph.tokens_issued == 2


def test_a_page_that_is_not_json_is_a_source_failure(graph):
    graph.bad_json = True
    with pytest.raises(SourceError) as error:
        list(no_wait(graph).list_assets())
    assert error.value.code == "sharepoint_list_failed"


def test_unknown_modified_time_is_left_out(graph):
    graph.no_modified = True
    ref = next(r for r in no_wait(graph).list_assets() if r.locator == "notes.txt")
    assert "modified_ms" not in ref.metadata


# --- gap T116: a file past one read's limit, streamed through the encrypted spool ------------


def big_csv(count=400):
    return ("name,email\n" + "".join(f"Person {n},person{n}@example.com\n"
                                     for n in range(count))).encode()


def small_limits(monkeypatch, tmp_path):
    """One read's limit 4,000 bytes, parts of about 3,000 characters; the spools in a folder of
    the test's own, so it can be seen empty after the run."""
    import tempfile

    from pii_app.extract import core
    from pii_app.jobs import files

    monkeypatch.setattr(core, "MAX_BYTES", 4_000)
    monkeypatch.setattr(core, "MAX_CHARS", 1_000)
    monkeypatch.setattr(files, "PART_CHARS", 3_000)
    spools = tmp_path / "spools"
    spools.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(spools))
    return spools


def run_streamed(tmp_path, job):
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    outcome = run_job(job, store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),
                      settings=Settings(provider="none", ocr=False),
                      config=RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120,
                                          claim_ttl_seconds=300))
    return outcome, store


def streamed_asset(store, job, name):
    """The asset, and how many distinct emails were found in it."""
    source_id = store.ensure_source(job.name, job.source.kind)
    asset = next(a for a in store.assets_for_source(source_id) if a.locator.endswith(name))
    emails = {f.value_digest for f in store.findings_for_source(source_id)
              if f.asset_id == asset.id and f.entity == "EMAIL"}
    return asset, len(emails)


def assert_read_in_parts(asset, emails, spools):
    meta = asset.asset_metadata
    assert asset.coverage == "full" and meta["read_streamed"] and meta["snapshot"] is True
    assert meta["read_in_parts"] > 3 and emails == 400
    assert list(spools.iterdir()) == []  # the spool is gone


def test_a_file_past_the_limit_is_streamed_through_the_spool_and_read_in_parts(
        graph, tmp_path, monkeypatch):
    spools = small_limits(monkeypatch, tmp_path)
    monkeypatch.setitem(FILES, "f1", ("staff.csv", big_csv()))
    j = Job.model_validate({"version": 1, "name": "hr-site", "source": {
        "kind": "sharepoint", **source(graph), "include": ["Payroll/staff.csv"]}})
    outcome, store = run_streamed(tmp_path, j)
    assert outcome.status == "completed" and outcome.summary["failures"] == {}
    assert_read_in_parts(*streamed_asset(store, j, "staff.csv"), spools)
    assert graph.auth_seen_on_download and set(graph.auth_seen_on_download) == {None}
    store.close()


def test_a_download_that_breaks_off_fails_the_file_never_reads_it_short(
        graph, tmp_path, monkeypatch):
    spools = small_limits(monkeypatch, tmp_path)
    monkeypatch.setitem(FILES, "f1", ("staff.csv", big_csv()))
    graph.cut_download = True
    j = Job.model_validate({"version": 1, "name": "hr-site", "source": {
        "kind": "sharepoint", **source(graph), "include": ["Payroll/staff.csv"]}})
    outcome, store = run_streamed(tmp_path, j)
    assert outcome.summary["failures"] == {"read_failed": 1}
    asset, _ = streamed_asset(store, j, "staff.csv")
    assert asset.coverage == "failed:read_failed" and list(spools.iterdir()) == []
    store.close()


# gap T117 S9c: changes runs from Graph's delta feed (opt-in per job, the user's choice): a full
# run takes the checkpoint before it lists; a changes run reads what changed, marks what the feed
# says is gone as removed at once (the user's choice), and moves the checkpoint on.
def delta_job(**extra):
    return Job.model_validate({"version": 1, "name": "hr-site", "changes": "delta",
                               "changes_every_minutes": 60, "full_rescan_every": 1000,
                               "source": {"kind": "sharepoint", **extra}})


@pytest.fixture
def delta_run(graph, tmp_path, monkeypatch):
    monkeypatch.setattr("pii_app.connectors.sharepoint.time.sleep", lambda s: None)
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url, clock=Clock())
    job = delta_job(**source(graph))
    kwargs = dict(store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),
                  settings=SETTINGS, config=CONFIG)

    def run(**more):
        store.clock.now += 1_000
        return run_job(job, **kwargs, **more)

    yield store, run
    store.close()


def held(store):
    """Each asset's locator -> whether it still counts as listed."""
    source_id = store.ensure_source("hr-site", "sharepoint")
    gone = store.unlisted_asset_ids(source_id)
    with store.engine.connect() as conn:
        rows = conn.execute(store_mod.assets.select().where(
            store_mod.assets.c.source_id == source_id)).all()
    return {r.locator: r.id not in gone for r in rows}


def file_item(item_id, name, parent, etag):
    return {"id": item_id, "name": name, "file": {}, "eTag": etag, "size": 40,
            "lastModifiedDateTime": "2026-12-01T10:00:00Z", "parentReference": {"id": parent}}


def test_a_changes_run_reads_what_changed_and_marks_what_is_gone(delta_run, graph, monkeypatch):
    store, run = delta_run
    first = run()
    assert first.status == "partial"  # secret.txt is refused (403), as before
    source_id = store.ensure_source("hr-site", "sharepoint")
    state = store.change_checkpoint(source_id)
    assert state["delta"].endswith("token=t0") and state["root"] == "root1"
    assert list(state["folders"]) == ["dirA"] and "Payroll" not in json.dumps(state)
    full_started = store.last_run_started_ms(source_id)
    monkeypatch.setitem(FILES, "f2", ("notes.txt", b"call 555-123-4567 or write to new@example.com"))
    graph.delta = {  # two pages: the delta link comes with the last
        "t0": {"value": [file_item("f2", "notes.txt", "root1", "e2b"),
                         {"id": "root1", "root": {}, "folder": {}}], "more": "t0b"},
        "t0b": {"value": [{"id": "f1", "deleted": {}},
                          file_item("f4", "secret.txt", "elsewhere", "ef4")], "next": "t1"}}
    listed = len([c for c in graph.calls if c.endswith("/children")])
    changes = run(delta=True)
    assert changes.status == "changes" and changes.summary["changes"] == {"read": 1, "removed": 2}
    assert len([c for c in graph.calls if c.endswith("/children")]) == listed  # no listing
    assert held(store) == {"notes.txt": True, "Payroll/staff.csv": False,
                           "Payroll/secret.txt": False}
    assert store.change_checkpoint(source_id)["delta"].endswith("token=t1")
    assert store.last_run_started_ms(source_id) == full_started  # the full run is not pushed back
    assert run(delta=True).summary["changes"] == {"read": 0, "removed": 0}  # nothing new at t1
    run()  # the next full run lists them again: no longer removed
    assert held(store) == {"notes.txt": True, "Payroll/staff.csv": True,
                           "Payroll/secret.txt": True}


def test_a_delta_jobs_full_run_is_its_baseline_and_a_changes_run_is_not(delta_run, graph):
    store, run = delta_run  # gap T120 (infra R2, R23)
    run()
    run(delta=True)
    changes, full = store.runs_for_source(store.ensure_source("hr-site", "sharepoint"), 5)
    assert full.versions["baseline"]["consistency"] == "baseline_plus_changes"
    assert full.versions["baseline"]["cutoff_ms"] == full.started_ms
    assert "baseline" not in changes.versions


def test_a_renamed_folder_is_listed_again_and_its_old_paths_are_gone(delta_run, graph):
    store, run = delta_run
    run()
    graph.items["dirA"] = {"id": "dirA", "name": "Pay 2026", "folder": {},
                           "parentReference": {"id": "root1", "path": "/drives/d1/root:"}}
    graph.delta = {"t0": {"value": [{"id": "dirA", "name": "Pay 2026", "folder": {},
                                     "parentReference": {"id": "root1"}}], "next": "t1"}}
    changes = run(delta=True)
    assert changes.status == "changes_partial"  # secret.txt is still refused
    assert held(store) == {"notes.txt": True, "Payroll/staff.csv": False,
                           "Payroll/secret.txt": False, "Pay 2026/staff.csv": True,
                           "Pay 2026/secret.txt": True}
    # gap T117 S9c: what failed is delivered again by the next changes run, so the checkpoint
    # stays where it was (a changes run that read everything moves it; the test above)
    assert changes.summary["changes"]["checkpoint_kept"] is True
    source_id = store.ensure_source("hr-site", "sharepoint")
    assert store.change_checkpoint(source_id)["delta"].endswith("token=t0")
    assert run(delta=True).status == "changes_partial"  # the same changes, read again


def test_a_folder_listed_twice_in_one_feed_is_as_its_last_entry_says(delta_run, graph):
    """A folder renamed again between the feed's pages comes twice: as its last entry says,
    never alternating between the two for good."""
    store, run = delta_run
    run()
    graph.items["dirA"] = {"id": "dirA", "name": "Pay 2026", "folder": {},
                           "parentReference": {"id": "root1", "path": "/drives/d1/root:"}}
    graph.delta = {"t0": {"value": [{"id": "dirA", "name": "Pay 2025", "folder": {},
                                     "parentReference": {"id": "root1"}}], "more": "t0b"},
                   "t0b": {"value": [{"id": "dirA", "name": "Pay 2026", "folder": {},
                                      "parentReference": {"id": "root1"}}], "next": "t1"}}
    run(delta=True)
    assert held(store) == {"notes.txt": True, "Payroll/staff.csv": False,
                           "Payroll/secret.txt": False, "Pay 2026/staff.csv": True,
                           "Pay 2026/secret.txt": True}


def test_a_deleted_folder_takes_its_files_with_it(delta_run, graph):
    store, run = delta_run
    run()
    graph.delta = {"t0": {"value": [{"id": "dirA", "deleted": {}, "folder": {}}], "next": "t1"}}
    assert run(delta=True).summary["changes"] == {"read": 0, "removed": 2}
    assert held(store) == {"notes.txt": True, "Payroll/staff.csv": False,
                           "Payroll/secret.txt": False}
    source_id = store.ensure_source("hr-site", "sharepoint")
    assert store.change_checkpoint(source_id)["folders"] == {}


def test_an_expired_delta_link_fails_the_changes_run_and_waits_for_a_full_run(delta_run, graph):
    store, run = delta_run
    assert run(delta=True).status == "changes_waiting"  # no full run has taken a checkpoint
    run()
    graph.delta_gone = True
    expired = run(delta=True)
    assert (expired.status, expired.summary["error"]) == ("failed", "sharepoint_changes_expired")
    source_id = store.ensure_source("hr-site", "sharepoint")
    assert store.change_checkpoint(source_id) is None
    assert run(delta=True).status == "changes_waiting"
    graph.delta_gone = False
    run()
    assert store.change_checkpoint(source_id) is not None
    assert all(held(store).values())  # an expired feed never makes anything look gone


def test_change_feeds_are_opt_in_and_scheduled_between_full_runs(delta_run, graph):
    from pii_app.jobs.scheduler import NEVER_MS, Scheduler

    store, run = delta_run
    job = delta_job(**source(graph)).model_copy(update={"interval_minutes": 10080})
    scheduler = Scheduler([job], store, lambda j, **k: run(), run_delta=lambda j: run(delta=True))
    assert scheduler.delta_due_ms(job) == NEVER_MS  # before a full run took a checkpoint
    run()
    source_id = store.ensure_source("hr-site", "sharepoint")
    assert scheduler.delta_due_ms(job) == store.last_run_started_ms(source_id) + 3_600_000
    store.clock.now += 3_600_000
    assert scheduler.run_delta_due() == 1 and scheduler.run_delta_due() == 0
    assert scheduler.due_ms(job) == store.last_run_started_ms(source_id) + 10080 * 60_000
    off = Job.model_validate({"version": 1, "name": "hr-site", "interval_minutes": 60,
                              "source": {"kind": "sharepoint", **source(graph)}})
    assert Scheduler([off], store, lambda j, **k: None,
                     run_delta=lambda j: None).delta_due_ms(off) == NEVER_MS
    with pytest.raises(ValueError):  # a feed only where the source has one
        Job.model_validate({"version": 1, "name": "x", "changes": "delta",
                            "changes_every_minutes": 60, "source": {"kind": "fs", "root": "/x"}})
    with pytest.raises(ValueError):  # and how often
        Job.model_validate({"version": 1, "name": "x", "changes": "delta",
                            "source": {"kind": "sharepoint", **source(graph)}})


def test_a_ledger_run_accepts_a_change_feed(graph):
    from pii_app.jobs.ledger import check_ledger_job

    check_ledger_job(delta_job(**source(graph)))  # gap T126 (test_ledger_runs.py runs it)
