"""Source runs on the Scans page (web W41): progress as a run goes, a reviewer's Pause /
Resume / Stop read between files, and a folder run giving way to a queued upload. Files not
reached keep their earlier state. Invented values only."""

import pytest
from test_folder_sources import (  # noqa: F401  (fixtures and helpers)
    CONFIG,
    KEYRING,
    SETTINGS,
    _client,
    as_,
    share,
)
from test_worker import env, make_scan, make_worker  # noqa: F401  (fixture)

import pii_app.api.routes as api
from pii_app.jobs import jobs
from pii_app.jobs.folders import FolderScans, folder_job
from pii_app.jobs.jobs import RunnerConfig, run_job
from pii_app.pipeline import Pipeline


@pytest.fixture(autouse=True)
def every_file(monkeypatch):
    """Read a Pause or Stop before every file, so a test can stop a run after the first."""
    monkeypatch.setattr(jobs, "CONTROL_CHECK_SECONDS", 0.0)


def after_first_file(monkeypatch, then):
    """Call `then()` once the run has read its first file."""
    real = jobs._scan_asset
    calls = []

    def scan(*args, **kwargs):
        outcome = real(*args, **kwargs)
        calls.append(1)
        if len(calls) == 1:
            then()
        return outcome

    monkeypatch.setattr(jobs, "_scan_asset", scan)


def folders(store):
    return FolderScans(store, Pipeline(), KEYRING, SETTINGS, lambda: None, config=CONFIG)


def running_id(store):
    [run] = [r for r in store.source_runs(0)[0] if r["status"] == "running"]
    return run["id"]


def test_sap_run_history_exposes_only_whitelisted_connector_counters(env):  # noqa: F811
    store, _ = env
    source_id = store.ensure_source("sap telemetry", "s4hana")
    run_id, lease = store.start_run(source_id, {}, {}, stale_after_ms=60_000)
    assert lease is not None
    store.finish_run(lease, "completed", {"connector": {
        "http_requests": 17, "http_failures": 2, "throttled_retries": 1,
        "auth_renewals": 1, "cursor_expired_restarts": 1,
        "provider_budget_wait_ms": 1_250, "provider_budget_deferrals": 1,
        "throttle_retry_wait_ms": 2_500,
        "endpoint": "https://example.invalid", "raw_record": "synthetic-secret",
    }})
    row = next(row for row in store.source_runs(0)[0] if row["id"] == run_id)
    assert row["sap_telemetry"] == {
        "http_requests": 17, "http_failures": 2, "throttled_retries": 1,
        "auth_renewals": 1, "cursor_expired_restarts": 1,
        "provider_budget_wait_ms": 1_250, "provider_budget_deferrals": 1,
        "throttle_retry_wait_ms": 2_500,
    }

    hana_source = store.ensure_source("HANA telemetry", "sql")
    hana_id, hana_lease = store.start_run(hana_source, {}, {}, stale_after_ms=60_000)
    assert hana_lease is not None
    store.finish_run(hana_lease, "completed", {"connector": {
        "provider_budget_wait_ms": 750, "provider_budget_deferrals": 1,
        "database_url": "hana://user:password@internal.example",
    }})
    hana = next(row for row in store.source_runs(0)[0] if row["id"] == hana_id)
    assert hana["sap_telemetry"] == {
        "provider_budget_wait_ms": 750, "provider_budget_deferrals": 1,
    }


# web W41: Pause between files; the files read keep their results; Resume asks for the
# folder again, and the new run skips what it already read and goes on
def test_pause_then_resume_goes_on_from_the_files_not_read(env, share, monkeypatch):  # noqa: F811
    store, _ = env
    store.add_folder_source("share", str(share), None, "alex", scan_now=True)
    after_first_file(monkeypatch, lambda: store.control_run(running_id(store), "pause", "sam"))
    assert folders(store).run_once() is True
    [paused] = store.source_runs(0)[0]
    assert (paused["status"], paused["reason"], paused["control_by"]) == ("paused", "requested", "sam")
    assert (paused["assets_total"], paused["assets_done"], paused["started_by"]) == (3, 1, "alex")
    assert paused["resumable"] is True
    source_id = store.ensure_source("share", "fs")
    assert store.latest_run(source_id, ("completed", "partial")) is None  # nothing taken as gone

    assert store.control_run(paused["id"], "resume", "sam") == "resumed"
    # The source's history says who resumed it (web W24's source events)
    assert [(e["action"], e["actor"]) for e in store.source_events("share")][0] == ("scan_resumed", "sam")
    # Until the worker starts it, the scan is still on the list, waiting (not gone)
    [waiting] = store.source_runs(0)[0]
    assert (waiting["id"], waiting["status"]) == (paused["id"], "resumed")
    monkeypatch.undo()  # no more pausing: the resumed run reads to the end
    assert folders(store).run_once() is True
    # The paused run gives its place to the one that goes on: one row, not two
    [newest] = store.source_runs(0)[0]
    assert (newest["status"], newest["started_by"], newest["assets_done"]) == ("completed", "sam", 3)
    assert {a.locator for a in store.assets_for_source(source_id)} == {
        "notes.txt", "people.csv", "HR/staff.txt"}


# web W41: Stop on a running run ends it stopped; Stop on a paused one ends it at once
def test_stop_ends_a_running_or_a_paused_run(env, share, monkeypatch):  # noqa: F811
    store, _ = env
    store.add_folder_source("share", str(share), None, "alex", scan_now=True)
    after_first_file(monkeypatch, lambda: store.control_run(running_id(store), "stop", "sam"))
    folders(store).run_once()
    [stopped] = store.source_runs(0)[0]
    assert (stopped["status"], stopped["assets_done"]) == ("stopped", 1)
    assert store.folder_sources()[0]["requested_ms"] is None  # not asked for again

    store.request_folder_scan("share", "alex")
    after_first_file(monkeypatch, lambda: store.control_run(running_id(store), "pause", "sam"))
    folders(store).run_once()
    paused = store.source_runs(0)[0][0]
    assert store.control_run(paused["id"], "stop", "sam") == "stopped"
    assert store.source_runs(0)[0][0]["status"] == "stopped"


# web W41: an upload scan is a row of its own on the page, not also a source run
def test_upload_scans_are_not_listed_as_source_runs(env):  # noqa: F811
    store, storage = env
    scan_id = make_scan(store, storage, [b"Call 555-123-4567\n"])
    make_worker(store, storage).run_once()
    assert store.get_scan(scan_id)["state"] == "completed"
    assert store.source_runs(0)[0] == []


# web W41, gap T59: a folder run gives way to an upload queued while it runs, then goes on
def test_a_folder_run_gives_way_to_a_queued_upload(env, share, monkeypatch):  # noqa: F811
    store, storage = env
    store.add_folder_source("share", str(share), None, "alex", scan_now=True)
    after_first_file(monkeypatch, lambda: make_scan(store, storage, [b"Call 555-123-4567\n"]))
    folders(store).run_once()
    [paused] = store.source_runs(0)[0]
    assert (paused["status"], paused["reason"], paused["control"]) == ("paused", "uploads_first", None)
    assert store.folder_sources()[0]["requested_by"] == "alex"  # asked for again, as before
    assert [(e["action"], e["actor"]) for e in store.source_events("share")][0] == (
        "gave_way_to_uploads", "worker")


# web W41: a job run from the CLI does not give way, and can't be resumed from the page
def test_a_cli_run_does_not_give_way_and_is_not_resumable(env, share, monkeypatch):  # noqa: F811
    store, storage = env
    after_first_file(monkeypatch, lambda: make_scan(store, storage, [b"Call 555-123-4567\n"]))
    job = folder_job({"name": "cli-share", "root": str(share), "interval_minutes": None})
    outcome = run_job(job, store=store, pipeline=Pipeline(), keyring=KEYRING, settings=SETTINGS,
                      config=RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120))
    assert outcome.status == "completed"
    [run] = store.source_runs(0)[0]
    assert (run["resumable"], run["findings_found"] > 0) == (False, True)
    with pytest.raises(ValueError, match="run_not_controllable"):
        store.control_run(run["id"], "pause", "sam")  # it has finished
    with pytest.raises(ValueError, match="run_not_found"):
        store.control_run("nope", "stop", "sam")


def test_a_paused_cli_run_cannot_be_resumed_here(env, share, monkeypatch):  # noqa: F811
    store, _ = env
    after_first_file(monkeypatch, lambda: store.control_run(running_id(store), "pause", "sam"))
    job = folder_job({"name": "cli-share", "root": str(share), "interval_minutes": None})
    outcome = run_job(job, store=store, pipeline=Pipeline(), keyring=KEYRING, settings=SETTINGS,
                      config=RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120))
    assert (outcome.status, outcome.exit_code) == ("paused", jobs.EXIT_PARTIAL)
    [run] = store.source_runs(0)[0]
    with pytest.raises(ValueError, match="run_not_resumable"):
        store.control_run(run["id"], "resume", "sam")


# web W41: anyone signed in sees the runs; a reviewer, named, controls them
def test_the_api_lists_runs_and_a_reviewer_controls_them(monkeypatch, tmp_path, share):  # noqa: F811
    with _client(monkeypatch, tmp_path) as client:
        up = api.app.state.uploads
        up.store.add_folder_source("share", str(share), None, "reviewer-person", scan_now=True)
        after_first_file(monkeypatch, lambda: up.store.control_run(running_id(up.store), "pause", "x"))
        folders(up.store).run_once()
        listed = client.get("/v1/source-runs", headers=as_("viewer"))
        assert listed.status_code == 200, listed.text
        [run] = listed.json()["runs"]
        assert (run["source"], run["kind"], run["status"]) == ("share", "fs", "paused")
        assert str(share) not in listed.text and "notes.txt" not in listed.text
        url = f"/v1/source-runs/{run['id']}/control"
        refused = client.post(url, json={"action": "resume"}, headers=as_("viewer"))
        assert refused.status_code == 403
        done = client.post(url, json={"action": "resume"}, headers=as_("reviewer"))
        assert (done.status_code, done.json()) == (200, {"state": "resumed"})
        again = client.post(url, json={"action": "resume"}, headers=as_("reviewer"))
        assert (again.status_code, again.json()["detail"]) == (409, "run_not_controllable")
        assert client.post("/v1/source-runs/nope/control", json={"action": "stop"},
                           headers=as_("reviewer")).status_code == 404
        assert client.post(url, json={"action": "explode"}, headers=as_("reviewer")).status_code == 422


# web W11 (PRD S8; web K18): a reviewer controls only the runs they started; an admin any, and a
# scheduled run (started by no one) only an admin
def test_a_reviewer_controls_only_the_runs_they_started(monkeypatch, tmp_path, share):  # noqa: F811
    with _client(monkeypatch, tmp_path) as client:
        up = api.app.state.uploads
        up.store.add_folder_source("share", str(share), None, "admin-person", scan_now=True)
        after_first_file(monkeypatch, lambda: up.store.control_run(running_id(up.store), "pause", "x"))
        folders(up.store).run_once()
        [run] = client.get("/v1/source-runs", headers=as_("viewer")).json()["runs"]
        url = f"/v1/source-runs/{run['id']}/control"
        refused = client.post(url, json={"action": "stop"}, headers=as_("reviewer"))
        assert (refused.status_code, refused.json()["detail"]) == (403, "owner_required")
        assert up.store.source_runs(0)[0][0]["status"] == "paused"  # nothing changed
        done = client.post(url, json={"action": "stop"}, headers=as_("admin"))
        assert (done.status_code, done.json()) == (200, {"state": "stopped"})


def test_only_the_owner_controls_a_run_when_owners_are_asked(env, share, monkeypatch):  # noqa: F811
    store, _ = env
    store.add_folder_source("share", str(share), None, "alex", scan_now=True)
    after_first_file(monkeypatch, lambda: store.control_run(running_id(store), "pause", "alex"))
    folders(store).run_once()
    [run] = store.source_runs(0)[0]
    with pytest.raises(ValueError, match="owner_required"):
        store.control_run(run["id"], "stop", "sam", only_owner=True)
    assert store.control_run(run["id"], "stop", "alex", only_owner=True) == "stopped"


# web W46: a run names its source by the id the Findings page filters on (?source=)
def test_a_run_gives_its_sources_id_as_findings_name_it(env, share):  # noqa: F811
    store, _storage = env
    store.add_folder_source("share", str(share), None, "alex", scan_now=True)
    folders(store).run_once()
    [run] = store.source_runs(0)[0]
    found = store.source_findings()
    assert run["status"] == "completed" and found
    assert {f["source_id"] for f in found} == {run["source_id"]}


# web W48: a source asked to scan shows as queued until its run starts
def test_a_requested_source_is_queued_until_its_run_starts(monkeypatch, tmp_path, share):  # noqa: F811
    with _client(monkeypatch, tmp_path) as client:
        up = api.app.state.uploads
        up.store.add_folder_source("share", str(share), None, "alex", scan_now=True)
        body = client.get("/v1/source-runs", headers=as_("viewer")).json()
        assert body["runs"] == []
        [queued] = body["queued"]
        assert (queued["source"], queued["kind"], queued["requested_by"]) == ("share", "fs", "alex")
        assert set(queued) == {"source", "kind", "requested_by", "requested_ms"}  # names, never a place
        folders(up.store).run_once()
        body = client.get("/v1/source-runs", headers=as_("viewer")).json()
        assert body["queued"] == [] and body["runs"][0]["status"] == "completed"


# web W48: a run that gave way to an upload is asked for again; it is listed once, as its run
def test_a_paused_run_asked_for_again_is_not_listed_twice(monkeypatch, tmp_path, share):  # noqa: F811
    with _client(monkeypatch, tmp_path) as client:
        up = api.app.state.uploads
        up.store.add_folder_source("share", str(share), None, "alex", scan_now=True)
        after_first_file(monkeypatch, lambda: up.store.control_run(running_id(up.store), "pause", "x"))
        folders(up.store).run_once()
        up.store.request_after_uploads("share", "alex")
        body = client.get("/v1/source-runs", headers=as_("viewer")).json()
        assert [r["status"] for r in body["runs"]] == ["paused"] and body["queued"] == []
