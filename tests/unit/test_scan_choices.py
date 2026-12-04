"""web W113: a saved source's Scan Now may carry choices for that one scan (Choose Data and
Configure Detection): the objects to read, a full read, attached files, the data types to look
for. What a scan was not asked to read or look for is left as its last read recorded it, never
taken to be gone; the source's saved settings are unchanged. Invented values only."""

import pytest
import sqlalchemy as sa
from pydantic import ValidationError
from test_folder_sources import (  # noqa: F401  (fixtures and helpers)
    CONFIG,
    KEYRING,
    SETTINGS,
    _client,
    as_,
    share,
    store,
)
from test_run_controls import after_first_file, every_file, running_id  # noqa: F401  (fixture)
from test_store import url  # noqa: F401  (fixture)
from test_worker import env, make_scan  # noqa: F401  (fixture)

import pii_app.api.routes as api
from pii_app.jobs.folders import FolderScans
from pii_app.jobs.jobs import Job, ScanOptions
from pii_app.pipeline import Pipeline
from pii_app.store import store as store_mod


def folders(db):
    return FolderScans(db, Pipeline(), KEYRING, SETTINGS, lambda: None, config=CONFIG)


def latest(db, name="share"):
    return db.latest_run(db.ensure_source(name, "fs"))


def assets(db, name="share"):
    return {a.locator: a for a in db.assets_for_source(db.ensure_source(name, "fs"))}


def held(db, name="share"):
    """(locator, data type) of each finding found in its object's latest read."""
    by_id = {a.id: a for a in assets(db, name).values()}
    return {(by_id[f.asset_id].locator, f.entity) for f in db.findings_for_source(
        db.ensure_source(name, "fs")) if f.last_seen_run_id == by_id[f.asset_id].last_scanned_run_id}


def scan(db, name="share", options=None):
    assert db.request_folder_scan(name, "sam", options) is True
    assert folders(db).run_once() is True
    return latest(db, name)


def test_scan_options_are_checked():
    assert ScanOptions().model_dump(exclude_defaults=True) == {}
    for bad in ({"objects": []}, {"data_types": []}, {"objects": [""]}, {"objects": ["a"] * 1001},
                {"surprise": True}, {"full_read": "maybe"}):
        with pytest.raises(ValidationError):
            ScanOptions.model_validate(bad)


# Only a kind with attached files has the setting; the saved source is not changed.
def test_attached_files_change_only_that_scan_and_only_where_the_kind_has_them():
    org = Job.model_validate({"version": 1, "name": "org", "source": {
        "kind": "salesforce", "login_url": "https://acme.my.salesforce.com", "client_id": "k",
        "client_secret_secret": "/run/secrets/x", "files": False}})
    assert ScanOptions(files=True).applied_to(org).source.files is True
    assert org.source.files is False
    assert ScanOptions().applied_to(org) is org
    folder = Job.model_validate({"version": 1, "name": "f", "source": {"kind": "fs", "root": "/srv"}})
    assert ScanOptions(files=False).applied_to(folder) is folder


# Objects not chosen are not read and keep their last read (findings still current, never
# "not listed"); one changed since is still read by the next whole scan; a new one not chosen
# is not recorded at all.
def test_only_the_chosen_objects_are_read(env, share):  # noqa: F811
    db, _ = env
    db.add_folder_source("share", str(share), None, "alex", scan_now=False)
    scan(db)
    before = assets(db)
    (share / "notes.txt").write_text("Now write to kim.ito@example.com\n")
    (share / "new.txt").write_text("lee@example.org\n")
    (share / "people.csv").write_text("name,email\nRavi,ravi.k@example.org\n")
    run = scan(db, options={"objects": ["people.csv"]})
    assert run.status == "completed"
    assert run.summary["scan_options"] == {"objects": ["people.csv"]}
    assert run.summary["assets"] == {"skipped_not_chosen": 3, "scanned": 1}
    after = assets(db)
    assert "new.txt" not in after
    assert after["notes.txt"].asset_digest == before["notes.txt"].asset_digest  # not read
    assert after["people.csv"].last_scanned_run_id == run.id
    assert db.unlisted_asset_ids(db.ensure_source("share", "fs")) == set()
    assert ("notes.txt", "EMAIL") in held(db) and ("HR/staff.txt", "EMAIL") in held(db)

    whole = scan(db)  # no choices: the changed and the new file are read
    assert whole.summary.get("scan_options") is None
    after = assets(db)
    assert after["notes.txt"].last_scanned_run_id == whole.id and "new.txt" in after
    assert after["people.csv"].last_scanned_run_id == run.id  # unchanged: skipped as before


# "Only what changed" off: every listed object is read again.
def test_a_full_read_reads_unchanged_objects_again(env, share):  # noqa: F811
    db, _ = env
    db.add_folder_source("share", str(share), None, "alex", scan_now=False)
    scan(db)
    assert "skipped_unchanged" in scan(db).summary["assets"]
    run = scan(db, options={"full_read": True})
    assert run.summary["full_rescan"] is True and "skipped_unchanged" not in run.summary["assets"]
    assert {a.last_scanned_run_id for a in assets(db).values()} == {run.id}


# Looking for some data types keeps the others' findings (and the tier) as the last read held
# them, never "not found"; the next whole scan reads the object again for every type.
def test_a_scan_for_some_data_types_keeps_the_others(env, tmp_path):  # noqa: F811
    db, _ = env
    root = tmp_path / "desk"
    root.mkdir()
    (root / "card.txt").write_text("Mail asha.rao@example.com or call 555-123-4567\n")
    db.add_folder_source("desk", str(root), None, "alex", scan_now=False)
    scan(db, "desk")
    assert held(db, "desk") == {("card.txt", "EMAIL"), ("card.txt", "PHONE")}
    tier = assets(db, "desk")["card.txt"].tier

    run = scan(db, "desk", {"data_types": ["PHONE"], "full_read": True})
    assert assets(db, "desk")["card.txt"].last_scanned_run_id == run.id
    assert held(db, "desk") == {("card.txt", "EMAIL"), ("card.txt", "PHONE")}
    assert assets(db, "desk")["card.txt"].tier == tier

    (root / "card.txt").write_text("Call 555-123-4567\n")  # the e-mail removed
    scan(db, "desk", {"data_types": ["PHONE"]})
    assert ("card.txt", "EMAIL") in held(db, "desk")  # not looked for: not taken as gone
    whole = scan(db, "desk")
    assert assets(db, "desk")["card.txt"].last_scanned_run_id == whole.id  # read again
    assert held(db, "desk") == {("card.txt", "PHONE")}


# A request's choices go with it: to the run that claims it, to a run asked for again after
# giving way to an upload, and to a resumed run; a due run and a cancelled request carry none.
def test_a_due_run_or_a_cancelled_request_carries_no_choices(store, share):  # noqa: F811
    db = store
    db.add_folder_source("share", str(share), 60, "alex", scan_now=False)
    db.request_folder_scan("share", "sam", {"objects": ["notes.txt"]})
    assert db.cancel_source_request("share", "sam") is True
    assert db.folder_sources()[0]["request_options"] is None
    db.clock.now += 61 * 60_000
    assert db.claim_folder_scan()["request_options"] is None  # due, not asked for
    db.request_folder_scan("share", "sam", {"objects": ["notes.txt"]})
    assert db.claim_folder_scan()["request_options"] == {"objects": ["notes.txt"]}
    assert db.folder_sources()[0]["request_options"] is None  # cleared with the request


def test_choices_go_with_a_run_asked_for_again_or_resumed(env, share, monkeypatch):  # noqa: F811
    db, storage = env
    db.add_folder_source("share", str(share), None, "alex", scan_now=False)
    db.request_folder_scan("share", "sam", {"full_read": True})
    after_first_file(monkeypatch, lambda: make_scan(db, storage, [b"Call 555-123-4567\n"]))
    folders(db).run_once()
    assert db.folder_sources()[0]["request_options"] == {"full_read": True}  # asked for again
    monkeypatch.undo()

    after_first_file(monkeypatch, lambda: db.control_run(running_id(db), "pause", "sam"))
    folders(db).run_once()
    [paused] = [r for r in db.source_runs(0)[0] if r["status"] == "paused"][:1]
    monkeypatch.undo()
    assert db.control_run(paused["id"], "resume", "kim") == "resumed"
    assert db.folder_sources()[0]["request_options"] == {"full_read": True}
    assert db.claim_folder_scan()["request_options"] == {"full_read": True}


# Choices that no longer read refuse the run, never run it with the source's whole settings.
def test_stored_choices_that_no_longer_read_refuse_the_run(env, share):  # noqa: F811
    db, _ = env
    db.add_folder_source("share", str(share), None, "alex", scan_now=False)
    db.request_folder_scan("share", "sam", {"objects": []})
    folders(db).run_once()
    assert latest(db) is None
    event = db.source_events("share")[0]
    assert (event["action"], event["outcome"]) == ("run_refused", "scan_options_invalid")


def test_scan_now_takes_choices_checked_before_they_are_queued(monkeypatch, tmp_path, share):  # noqa: F811
    with _client(monkeypatch, tmp_path) as client:
        assert client.post("/v1/folder-sources", headers=as_("admin"),
                           json={"name": "s", "path": str(share)}).status_code == 201
        db = api.app.state.uploads.store
        for body, code in (({"data_types": ["NOT_A_TYPE"]}, "unknown_data_type"),):
            response = client.post("/v1/folder-sources/s/scan", headers=as_("admin"), json=body)
            assert (response.status_code, response.json()["detail"]) == (422, code)
        assert client.post("/v1/folder-sources/s/scan", headers=as_("admin"),
                           json={"objects": []}).status_code == 422
        chosen = {"objects": ["notes.txt"], "full_read": True, "data_types": ["EMAIL"]}
        assert client.post("/v1/folder-sources/s/scan", headers=as_("admin"),
                           json=chosen).status_code == 202
        assert db.folder_sources()[0]["request_options"] == chosen
        assert client.post("/v1/saved-sources/s/scan", headers=as_("admin")).status_code == 202
        assert db.folder_sources()[0]["request_options"] is None  # no body: its own settings
        assert client.post("/v1/folder-sources/s/scan", headers=as_("admin"),
                           json={}).status_code == 202
        assert db.folder_sources()[0]["request_options"] is None


def test_the_migration_adds_the_column(tmp_path):
    db_url = f"sqlite:///{tmp_path / 'm.db'}"
    store_mod.migrate(db_url)
    columns = {c["name"] for c in sa.inspect(sa.create_engine(db_url)).get_columns("folder_sources")}
    assert "request_options" in columns


# Choose Data's list: the objects the source listed last, masked as runs record them; none to
# choose before a first read, and a mail source is chosen by mailbox in its settings instead.
def test_the_objects_a_scan_can_choose_from(monkeypatch, tmp_path, share):  # noqa: F811
    with _client(monkeypatch, tmp_path) as client:
        client.post("/v1/folder-sources", headers=as_("admin"), json={"name": "s", "path": str(share)})
        listed = client.get("/v1/inventory/sources/s/objects", headers=as_("viewer")).json()
        assert listed == {"objects": [], "total": 0, "choosable": False, "reason": None}
        folders(api.app.state.uploads.store).run_once()
        listed = client.get("/v1/inventory/sources/s/objects", headers=as_("viewer")).json()
        assert [o["name"] for o in listed["objects"]] == ["HR/staff.txt", "notes.txt", "people.csv"]
        assert listed["choosable"] is True and listed["total"] == 3
        assert {o["rows"] for o in listed["objects"]} == {None}  # files: no row count
        assert client.get("/v1/inventory/sources/nope/objects",
                          headers=as_("viewer")).status_code == 404
