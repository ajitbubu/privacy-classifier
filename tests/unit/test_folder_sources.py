"""Folders on the scanning machine, chosen in the web UI and read in place (gap T59): the
folder picker, folder sources in the store, the worker running them only when no upload is
waiting, and the API's roles. Invented values only."""

import hashlib
import json
import os
import time
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from test_store import url  # noqa: F401  (fixture: SQLite, and PostgreSQL when configured)
from test_worker import env, make_scan  # noqa: F401  (fixture)

import pii_app.api.routes as api
from pii_app.audit.keys import KeyRing
from pii_app.jobs import folders, saved
from pii_app.jobs.folders import FolderError, FolderScans, browse, check_folder
from pii_app.jobs.jobs import RunnerConfig
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings, load_settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store, StoreError
from pii_app.worker import ScanWorker

SETTINGS = Settings(provider="none", ocr=False)
KEYRING = KeyRing("k1", {"k1": b"k" * 32})
CONFIG = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)
KEYS = {"viewer": "v" * 40, "reviewer": "r" * 40, "admin": "a" * 40}
MINUTE = 60_000


@pytest.fixture
def share(tmp_path):
    """share/ with supported and unsupported files, subfolders, and links that are never
    listed or followed."""
    root = tmp_path / "share"
    (root / "HR").mkdir(parents=True)
    (root / "zeta").mkdir()
    (root / "Archive").mkdir()
    (root / "notes.txt").write_text("Write to asha.rao@example.com\n")
    (root / "people.csv").write_text("name,email\nRavi,ravi@example.org\n")
    (root / "tool.exe").write_bytes(b"MZ")
    (root / "HR" / "staff.txt").write_text("sam.lee@example.net\n")
    (root / "to-hr").symlink_to(root / "HR")
    (root / "linked.txt").symlink_to(root / "notes.txt")
    return root


# --- the folder picker ---------------------------------------------------------------

# gap T59: subfolders by name, links never listed, files of a supported type counted.
def test_a_folder_lists_its_subfolders_and_counts_supported_files(share):
    listed = browse(str(share), ())
    assert [f["name"] for f in listed["folders"]] == ["Archive", "HR", "zeta"]
    assert listed["folders"][1]["path"] == str(share / "HR")
    assert listed["supported_files"] == 2  # notes.txt, people.csv; not the link or the .exe
    assert listed["parent"] == str(share.parent) and listed["truncated"] is False
    assert browse(None, ()) == {"path": None, "parent": None, "supported_files": 0,
                                "truncated": False, "folders": [{"name": os.sep, "path": os.sep}]}
    assert browse(os.sep, ())["parent"] is None


# gap T59: with PII_SCAN_ROOTS only folders under them, and a root has no parent to climb to.
def test_roots_limit_what_can_be_browsed(share):
    roots = (str(share),)
    assert browse(None, roots)["folders"] == [{"name": str(share), "path": str(share)}]
    assert browse(str(share), roots)["parent"] is None
    assert browse(str(share / "HR"), roots)["parent"] == str(share)
    with pytest.raises(FolderError) as error:
        browse(str(share.parent), roots)
    assert error.value.code == "folder_outside_roots"
    with pytest.raises(FolderError):
        browse(str(share) + "-other", roots)  # a sibling whose name starts the same


@pytest.mark.parametrize("path, code", [
    ("relative/path", "folder_path_invalid"), ("", "folder_path_invalid"),
    ("/a/\x00b", "folder_path_invalid"),
])
def test_bad_paths_are_refused(path, code):
    with pytest.raises(FolderError) as error:
        check_folder(path, ())
    assert error.value.code == code


def test_links_dotdot_and_missing_folders_are_refused(share):
    for path, code in ((str(share / "to-hr"), "folder_is_link"),
                       (str(share / "to-hr" / "deeper"), "folder_is_link"),
                       (f"{share}/HR/../zeta", "folder_path_invalid"),
                       (str(share / "gone"), "folder_not_found"),
                       (str(share / "notes.txt"), "folder_not_found")):
        with pytest.raises(FolderError) as error:
            check_folder(path, ())
        assert error.value.code == code, path
    assert check_folder(str(share) + "/", ()) == str(share)


def test_a_big_folder_is_listed_in_part(share, monkeypatch):
    monkeypatch.setattr(folders, "MAX_FOLDERS", 1)
    listed = browse(str(share), ())
    assert len(listed["folders"]) == 1 and listed["truncated"] is True
    monkeypatch.setattr(folders, "MAX_FOLDERS", 500)
    monkeypatch.setattr(folders, "MAX_ENTRIES", 2)
    assert browse(str(share), ())["truncated"] is True


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every folder")
def test_an_unreadable_folder_is_a_fixed_code(share):
    (share / "HR").chmod(0)
    try:
        with pytest.raises(FolderError) as error:
            browse(str(share / "HR"), ())
        assert error.value.code == "folder_not_readable"
    finally:
        (share / "HR").chmod(0o755)


# --- folder sources in the store --------------------------------------------------------

class Clock:
    def __init__(self):
        self.now = 1_800_000_000_000

    def __call__(self):
        return self.now


@pytest.fixture
def store(url):  # noqa: F811
    store_mod.migrate(url)
    made = Store(url, clock=Clock())
    yield made
    made.close()


# gap T59: Run Now first (oldest first), then a source whose interval has passed; each claim
# is won once, and an attempt counts as a run for the interval.
def test_claims_run_now_first_then_due_sources(store, share):
    clock = store.clock
    store.add_folder_source("weekly", str(share), 60, "alex", scan_now=False)
    store.add_folder_source("asked", str(share), None, "alex", scan_now=True)
    assert store.claim_folder_scan()["name"] == "asked"
    assert store.claim_folder_scan() is None  # "weekly" was added just now: not due yet
    clock.now += 60 * MINUTE
    claimed = store.claim_folder_scan()
    assert claimed["name"] == "weekly" and claimed["last_attempt_ms"] == clock.now
    assert store.claim_folder_scan() is None  # its attempt starts the next interval
    clock.now += 60 * MINUTE
    assert store.request_folder_scan("asked", "sam") is True
    assert [store.claim_folder_scan()["name"] for _ in range(2)] == ["asked", "weekly"]
    assert store.request_folder_scan("nope", "sam") is False


# web W23: the canvas's on/off switch. Off, a saved source is not run when due; Scan Now
# still runs it; on again, its schedule goes on. Each change is a source event with who.
def test_a_schedule_switched_off_is_not_run_when_due(store, share):
    clock = store.clock
    store.add_folder_source("weekly", str(share), 60, "alex", scan_now=False)
    assert store.set_schedule_on("weekly", False, "sam") is True
    assert store.set_schedule_on("nope", False, "sam") is False
    row = store.saved_source("weekly")
    assert (row["schedule_off_by"], row["schedule_off_ms"]) == ("sam", clock.now)
    clock.now += 61 * MINUTE
    assert store.claim_folder_scan() is None  # due, but off
    store.request_folder_scan("weekly", "sam")
    assert store.claim_folder_scan()["name"] == "weekly"  # Scan Now still runs it
    assert store.set_schedule_on("weekly", True, "sam") is True
    assert store.saved_source("weekly")["schedule_off_ms"] is None
    clock.now += 61 * MINUTE
    assert store.claim_folder_scan()["name"] == "weekly"
    assert [(e["action"], e["actor"]) for e in store.source_events("weekly")][:3] == [
        ("schedule_on", "sam"), ("scan_requested", "sam"), ("schedule_off", "sam")]


# gap T59: two workers reading the same request: only the one whose update lands runs it.
def test_a_claim_lost_to_another_worker_is_not_run(store, share, url, monkeypatch):  # noqa: F811
    other = Store(url, clock=store.clock)
    store.add_folder_source("share", str(share), None, "alex", scan_now=True)
    real = store._read

    @contextmanager
    def read_then_race():
        with real() as conn:
            yield conn
        assert other.claim_folder_scan()["name"] == "share"  # wins in between

    monkeypatch.setattr(store, "_read", read_then_race)
    assert store.claim_folder_scan() is None
    other.close()


def test_a_name_is_used_by_one_source_only(store, share):
    store.add_folder_source("share", str(share), None, "alex", scan_now=False)
    with pytest.raises(StoreError, match="source_name_taken"):
        store.add_folder_source("share", str(share / "HR"), None, "alex", scan_now=False)
    store.ensure_source("from-a-job-file", "sql")
    with pytest.raises(StoreError, match="source_name_taken"):
        store.add_folder_source("from-a-job-file", str(share), None, "alex", scan_now=False)
    assert store.delete_folder_source("share") is True
    assert store.delete_folder_source("share") is False
    assert store.folder_sources() == []


# --- the worker ------------------------------------------------------------------------

def worker_with_folders(store, storage, **folder_options):
    worker = ScanWorker(store, storage, Pipeline(), KEYRING, SETTINGS, poll_seconds=0.1)
    worker.folder_scans = FolderScans(store, Pipeline(), KEYRING, SETTINGS, worker.heartbeat,
                                      config=CONFIG, **folder_options)
    return worker


# gap T59 (uploads first): with an upload scan queued, the worker scans it and leaves the
# folder source waiting; the next pass reads the folder in place.
def test_the_worker_runs_a_folder_source_only_when_no_upload_waits(env, share):  # noqa: F811
    store, storage = env
    scan_id = make_scan(store, storage, [b"Call 555-123-4567\n"])
    store.add_folder_source("share", str(share), None, "alex", scan_now=True)
    worker = worker_with_folders(store, storage)
    assert worker.step() is True
    assert store.get_scan(scan_id)["state"] == "completed"
    assert store.folder_sources()[0]["requested_ms"] is not None  # still waiting
    assert worker.step() is True
    assert store.folder_sources()[0]["requested_ms"] is None
    source_id = store.ensure_source("share", "fs")
    assets = {a.locator for a in store.assets_for_source(source_id)}
    assert assets == {"notes.txt", "people.csv", "HR/staff.txt"}  # in place; no link read
    emails = {f.entity for f in store.findings_for_source(source_id)}
    assert "EMAIL" in emails
    assert worker.step() is False  # nothing left to do


# gap T59: the worker's heartbeat goes on while a long folder scan runs.
def test_the_heartbeat_goes_on_during_a_folder_scan(env, share, monkeypatch):  # noqa: F811
    store, storage = env
    beats = []
    monkeypatch.setattr(saved, "run_job", lambda *a, **k: time.sleep(0.2))
    store.add_folder_source("share", str(share), None, "alex", scan_now=True)
    scans = FolderScans(store, Pipeline(), KEYRING, SETTINGS, lambda: beats.append(1),
                        config=CONFIG, heartbeat_seconds=0.02)
    assert scans.run_once() is True
    assert len(beats) >= 3


# gap T59: the folder is checked again when its run starts; a refused one is not run.
def test_a_folder_that_became_a_link_is_not_run(env, share, tmp_path, monkeypatch):  # noqa: F811
    store, storage = env
    ran = []
    monkeypatch.setattr(saved, "run_job", lambda *a, **k: ran.append(1))
    store.add_folder_source("hr", str(share / "HR"), None, "alex", scan_now=True)
    (share / "HR").rename(tmp_path / "moved")
    (share / "HR").symlink_to(tmp_path / "moved")
    scans = FolderScans(store, Pipeline(), KEYRING, SETTINGS, lambda: None, config=CONFIG)
    assert scans.run_once() is True and ran == []
    assert store.claim_folder_scan() is None  # claimed and finished, not retried at once
    limited = Settings(provider="none", ocr=False, scan_roots=(str(tmp_path / "elsewhere"),))
    store.add_folder_source("share", str(share), None, "alex", scan_now=True)
    assert FolderScans(store, Pipeline(), KEYRING, limited, lambda: None,
                       config=CONFIG).run_once() is True and ran == []


# --- the API ---------------------------------------------------------------------------

def _digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _client(monkeypatch, tmp_path, roots: str | None = None):
    store_url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(store_url)
    key_file = tmp_path / "storage.key"
    key_file.write_bytes(bytes(range(32)))
    key_file.chmod(0o600)
    ring = tmp_path / "keyring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": "ab" * 32}}))
    keys = tmp_path / "api-keys.json"
    keys.write_text(json.dumps({_digest(key): {"actor": f"{role}-person", "role": role}
                                for role, key in KEYS.items()}))
    for name, value in {"PII_NER_PROVIDER": "none", "PII_STORE_URL": store_url,
                        "PII_DATA_DIR": str(tmp_path / "data"),
                        "PII_STORAGE_KEY_FILE": str(key_file), "PII_HMAC_KEYRING": str(ring),
                        "PII_API_KEYS_FILE": str(keys), "PII_OCR": "off"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("PII_API_KEY", raising=False)
    if roots is None:
        monkeypatch.delenv("PII_SCAN_ROOTS", raising=False)
    else:
        monkeypatch.setenv("PII_SCAN_ROOTS", roots)
    return TestClient(api.app)


def as_(role: str) -> dict[str, str]:
    return {"X-API-Key": KEYS[role], "X-PII-CSRF": "1"}


# gap T59: an admin browses, adds a folder source, asks for a scan and removes it; it then
# shows on the Sources list as a folder source once it has run.
def test_an_admin_adds_and_runs_a_folder_source(monkeypatch, tmp_path, share):
    with _client(monkeypatch, tmp_path) as client:
        listed = client.get("/v1/folders", params={"path": str(share)}, headers=as_("admin"))
        assert listed.status_code == 200 and listed.json()["supported_files"] == 2
        created = client.post("/v1/folder-sources", headers=as_("admin"),
                              json={"name": "team-share", "path": str(share) + "/",
                                    "interval_minutes": 1440})
        assert created.status_code == 201, created.text
        assert created.json()["root"] == str(share) and created.json()["requested_ms"]
        again = client.post("/v1/folder-sources", headers=as_("admin"),
                            json={"name": "team-share", "path": str(share)})
        assert (again.status_code, again.json()["detail"]) == (409, "source_name_taken")
        up = api.app.state.uploads
        FolderScans(up.store, Pipeline(), KEYRING, SETTINGS, lambda: None,
                    config=CONFIG).run_once()
        [source] = client.get("/v1/sources", headers=as_("viewer")).json()["sources"]
        assert source["name"] == "team-share" and source["folder_source"] is True
        assert source["scan_requested"] is False and source["schedule"]["interval_minutes"] == 1440
        assert str(share) not in json.dumps(source)  # the path is an admin's read only
        assert client.post("/v1/folder-sources/team-share/scan",
                           headers=as_("admin")).status_code == 202
        assert client.get("/v1/sources", headers=as_("viewer")).json()["sources"][0][
            "scan_requested"] is True
        assert client.post("/v1/folder-sources/nope/scan", headers=as_("admin")).status_code == 404
        [kept] = client.get("/v1/folder-sources", headers=as_("admin")).json()["folder_sources"]
        assert kept["created_by"] == "admin-person" and kept["requested_by"] == "admin-person"
        assert client.delete("/v1/folder-sources/team-share",
                             headers=as_("admin")).status_code == 204
        assert client.delete("/v1/folder-sources/team-share",
                             headers=as_("admin")).status_code == 404


# gap T59: browsing and folder sources are an admin's only; writes need the UI's CSRF header.
def test_only_an_admin_browses_or_adds_folders(monkeypatch, tmp_path, share):
    with _client(monkeypatch, tmp_path) as client:
        body = {"name": "s", "path": str(share)}
        for role in ("viewer", "reviewer"):
            assert client.get("/v1/folders", headers=as_(role)).status_code == 403
            assert client.get("/v1/folder-sources", headers=as_(role)).status_code == 403
            assert client.post("/v1/folder-sources", json=body,
                               headers=as_(role)).status_code == 403
            assert client.post("/v1/folder-sources/s/scan", headers=as_(role)).status_code == 403
            assert client.delete("/v1/folder-sources/s", headers=as_(role)).status_code == 403
        bare = client.post("/v1/folder-sources", json=body, headers={"X-API-Key": KEYS["admin"]})
        assert (bare.status_code, bare.json()["detail"]) == (403, "csrf_header_required")


@pytest.mark.parametrize("path, status, code", [
    ("relative", 422, "folder_path_invalid"), ("/no/such/folder/here", 404, "folder_not_found"),
])
def test_a_bad_folder_is_refused_with_its_code(monkeypatch, tmp_path, path, status, code):
    with _client(monkeypatch, tmp_path) as client:
        for response in (client.get("/v1/folders", params={"path": path}, headers=as_("admin")),
                         client.post("/v1/folder-sources", headers=as_("admin"),
                                     json={"name": "s", "path": path})):
            assert (response.status_code, response.json()["detail"]) == (status, code)


@pytest.mark.parametrize("field, value", [
    ("name", "has space"), ("name", "../x"), ("interval_minutes", 5), ("extra", 1),
])
def test_a_bad_folder_source_body_is_refused(monkeypatch, tmp_path, share, field, value):
    with _client(monkeypatch, tmp_path) as client:
        body = {"name": "s", "path": str(share), field: value}
        assert client.post("/v1/folder-sources", json=body,
                           headers=as_("admin")).status_code == 422


def test_pii_scan_roots_narrows_the_api(monkeypatch, tmp_path, share):
    with _client(monkeypatch, tmp_path, roots=str(share / "HR")) as client:
        assert client.get("/v1/folders", headers=as_("admin")).json()["folders"] == [
            {"name": str(share / "HR"), "path": str(share / "HR")}]
        outside = client.post("/v1/folder-sources", headers=as_("admin"),
                              json={"name": "s", "path": str(share)})
        assert (outside.status_code, outside.json()["detail"]) == (422, "folder_outside_roots")


def test_pii_scan_roots_must_be_absolute(monkeypatch):
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setenv("PII_SCAN_ROOTS", os.pathsep.join(["/data", "/mnt/shares/"]))
    assert load_settings().scan_roots == ("/data", "/mnt/shares")
    monkeypatch.setenv("PII_SCAN_ROOTS", "data")
    with pytest.raises(ValueError, match="absolute"):
        load_settings()
    monkeypatch.delenv("PII_SCAN_ROOTS")
    assert load_settings().scan_roots == ()
