"""web W23: the sources job files define, listed read-only with the schedule their scheduler
recorded; Scan Now for them while that scheduler runs; the on/off switch for a source saved
in the UI. Invented values only."""

import json

import pytest
from test_folder_sources import _client, as_, share  # noqa: F401  (share is a fixture)

import pii_app.api.routes as api
from pii_app.api.sources import SCHEDULER_SEEN_MS
from pii_app.store.store import StoreError

SCHEDULE = {"interval_minutes": 60, "schedule_hint": "hourly", "watch": False,
            "full_rescan_every": 7}


def job_file_source(store, name="finance"):
    """What `privacy-scan serve` records for a job file's source as it starts."""
    source_id = store.ensure_source(name, "fs")
    store.register_job_sources({source_id: SCHEDULE})
    return source_id


def sources(client, role="viewer"):
    return {s["name"]: s for s in client.get("/v1/sources", headers=as_(role)).json()["sources"]}


def test_a_job_file_source_is_listed_read_only_before_any_run(monkeypatch, tmp_path):
    with _client(monkeypatch, tmp_path) as client:
        job_file_source(api.app.state.uploads.store)
        view = sources(client)["finance"]
    assert (view["job_file"], view["saved_source"], view["status"]) == (True, False, "never_run")
    assert view["schedule"] == {"interval_minutes": 60, "hint": "hourly", "watch": False,
                                "full_rescan_every": 7, "at": None}  # web W93
    assert view["scheduler_running"] is True
    assert view["schedule_on"] is None  # a job file's schedule is the file's
    assert view["scan_requested"] is False
    assert view["latest_test"] is None
    assert view["last_completed_ms"] is None


def test_source_list_exposes_only_the_latest_connection_probe_result(monkeypatch, tmp_path):
    with _client(monkeypatch, tmp_path) as client:
        store = api.app.state.uploads.store
        job_file_source(store)
        store.record_source_event("finance", "fs", "tested", "source_unreachable", "admin")
        view = sources(client)["finance"]
    assert view["latest_test"]["ok"] is False
    assert view["latest_test"]["created_ms"] > 0
    assert "source_unreachable" not in json.dumps(view)
    assert "admin" not in json.dumps(view)


def test_scan_now_for_a_job_file_source_while_its_scheduler_runs(monkeypatch, tmp_path):
    with _client(monkeypatch, tmp_path) as client:
        store = api.app.state.uploads.store
        job_file_source(store)
        scan = lambda role: client.post("/v1/sources/finance/scan", headers=as_(role))  # noqa: E731
        assert scan("reviewer").status_code == 403  # an admin's, as a saved source's is
        assert scan("admin").status_code == 202
        assert sources(client)["finance"]["scan_requested"] is True
        assert store.job_file_sources()["finance"]["requested_by"] == "admin-person"
        missing = client.post("/v1/sources/nope/scan", headers=as_("admin"))
        assert (missing.status_code, missing.json()["detail"]) == (404, "source_not_found")

        # No scheduler has looked for a while (it stopped, or the job runs from cron):
        # nothing would pick a request up, so it is refused, and the page offers none.
        now = store.clock() + SCHEDULER_SEEN_MS + 1
        monkeypatch.setattr(store, "clock", lambda: now)
        assert sources(client)["finance"]["scheduler_running"] is False
        stale = scan("admin")
        assert (stale.status_code, stale.json()["detail"]) == (409, "scheduler_not_running")


def test_a_saved_source_keeps_its_own_scan_now(monkeypatch, tmp_path, share):  # noqa: F811
    with _client(monkeypatch, tmp_path) as client:
        store = api.app.state.uploads.store
        store.add_folder_source("finance", str(share), 60, "admin-person", scan_now=False)
        job_file_source(store)  # the same name and kind in a job file too
        assert client.post("/v1/sources/finance/scan", headers=as_("admin")).status_code == 404
        view = sources(client)["finance"]
        assert (view["saved_source"], view["job_file"]) == (True, False)


def test_the_schedule_switch_of_a_saved_source(monkeypatch, tmp_path, share):  # noqa: F811
    with _client(monkeypatch, tmp_path) as client:
        store = api.app.state.uploads.store
        store.add_folder_source("weekly", str(share), 60, "admin-person", scan_now=False)
        store.ensure_source("weekly", "fs")  # listed once it has a source row (as after a run)
        switch = lambda on, role="admin": client.put(  # noqa: E731
            "/v1/saved-sources/weekly/schedule", json={"on": on}, headers=as_(role))
        assert switch(False, "reviewer").status_code == 403
        assert switch(False).json() == {"on": False}
        assert sources(client)["weekly"]["schedule_on"] is False
        assert switch(True).json() == {"on": True}
        assert sources(client)["weekly"]["schedule_on"] is True
        assert client.put("/v1/saved-sources/nope/schedule", json={"on": False},
                          headers=as_("admin")).status_code == 404
        assert client.put("/v1/saved-sources/weekly/schedule", json={"on": "maybe"},
                          headers=as_("admin")).status_code == 422
        events = client.get("/v1/saved-sources/weekly/events", headers=as_("admin")).json()
        assert [(e["action"], e["actor"]) for e in events["events"]][:2] == [
            ("schedule_on", "admin-person"), ("schedule_off", "admin-person")]


def test_nothing_from_a_job_file_but_its_timing_reaches_the_page(monkeypatch, tmp_path):
    with _client(monkeypatch, tmp_path) as client:
        job_file_source(api.app.state.uploads.store)
        text = json.dumps(sources(client))
    assert "root" not in text and str(tmp_path) not in text


def test_revocation_fences_a_job_source_hides_it_and_stops_its_run(monkeypatch, tmp_path):
    with _client(monkeypatch, tmp_path) as client:
        store = api.app.state.uploads.store
        source_id = job_file_source(store, "revoked-finance")
        store.add_report("inventory", "source inventory", {}, "csv", 1,
                         "revoked-finance,masked", "admin-person")
        store.add_report("record", "upload record", {}, "csv", 1, "unrelated", "admin-person")
        # sap R18 (review M3): reports that never name the source hold nothing of it and stay,
        # whoever made them; a name that only contains it is another source
        store.add_report("risk", "other risk", {}, "csv", 1, "source,payroll,fs", "someone-else")
        store.add_report("summary", "longer name", {}, "html", 1,
                         "<td>revoked-finance-2</td>", "someone-else")
        run_id, lease = store.start_run(source_id, {}, {}, stale_after_ms=60_000)
        assert lease is not None
        store.enqueue_event(lease, "new_findings", {"source": "revoked-finance"})

        result = client.post("/v1/sources/revoked-finance/revoke", headers=as_("admin"))

        assert result.status_code == 200
        # sap R18 (user decision 2026-12-07): the response says nothing was purged
        body = result.json()
        assert {k: body[k] for k in ("source", "status", "results_hidden", "purge")} == {
            "source": "revoked-finance", "status": "revoked", "results_hidden": True,
            "purge": "not_performed"}
        assert "hidden" in body["note"] and "until retention or a manual purge" in body["note"]
        assert "revoked-finance" not in sources(client)
        assert store.source_id("revoked-finance") is None
        assert store.latest_run(source_id).status == "stopped"
        assert store.run_control(run_id) == ("stop", "admin-person")
        assert store.new_findings(run_id) == []
        assert store.claim_events(60_000, source_id=source_id) == []
        assert store.job_file_sources() == {}
        assert sorted(row["title"] for row in store.list_reports()) == [
            "longer name", "other risk", "upload record"]
        store.register_job_sources({source_id: SCHEDULE})
        assert store.job_file_sources() == {}
        try:
            store.ensure_source("revoked-finance", "fs")
        except StoreError as exc:
            assert exc.code == "source_revoked"
        else:
            raise AssertionError("revoked source was re-created")


def test_revocation_before_first_run_is_permanent(monkeypatch, tmp_path):
    with _client(monkeypatch, tmp_path) as client:
        store = api.app.state.uploads.store
        store.add_saved_source("never-scanned", "s4hana", None, "admin-person", False,
                               settings={"service": "A_BusinessPartner"},
                               credentials=b"encrypted-test-blob")
        assert client.post("/v1/sources/never-scanned/revoke",
                           headers=as_("admin")).status_code == 200
        assert store.saved_source("never-scanned") is None
        with pytest.raises(StoreError, match="source_revoked"):
            store.ensure_source("never-scanned", "s4hana")
        with pytest.raises(StoreError, match="source_revoked"):
            store.add_saved_source("never-scanned", "s4hana", None, "admin-person", False)


# sap R18 (user decision 2026-12-07): only Revoke blocks the name. Deleting a saved source
# removes its definition and credentials, leaves no tombstone, and the name can be used again;
# a run still going for it is stopped and fenced, its queued ledger work cancelled.
def test_deleting_a_saved_source_leaves_no_tombstone(monkeypatch, tmp_path):
    with _client(monkeypatch, tmp_path) as client:
        store = api.app.state.uploads.store
        store.add_saved_source("crm", "s4hana", None, "admin-person", False,
                               settings={"service": "A_BusinessPartner"},
                               credentials=b"encrypted-test-blob")
        deleted = client.delete("/v1/saved-sources/crm", headers=as_("admin"))
        assert deleted.status_code == 204
        assert store.saved_source("crm") is None
        again = store.add_saved_source("crm", "s4hana", None, "admin-person", False,
                                       settings={"service": "A_BusinessPartner"})
        assert again["name"] == "crm"
        source_id = store.ensure_source("crm", "s4hana")  # its first run, as before
        run_id, lease = store.start_run(source_id, {}, {}, stale_after_ms=60_000)
        assert lease is not None
        store.add_report("inventory", "kept", {}, "csv", 1, "source,crm,s4hana", "admin-person")

        assert client.delete("/v1/saved-sources/crm", headers=as_("admin")).status_code == 204

        assert store.latest_run(source_id).status == "stopped"
        assert store.latest_run(source_id).error_code == "source_deleted"
        assert [row["title"] for row in store.list_reports()] == ["kept"]  # nothing is hidden
        assert "crm" in sources(client)  # its runs stay under its name, as before 0051
        assert store.ensure_source("crm", "s4hana") == source_id  # no tombstone
        events = [e["action"] for e in store.source_events("crm")]
        assert "deleted" in events and "revoked" not in events


# gap T131 (review m1): a delete that stops a run keeps the source's figures for what that run
# committed, as a run's end or an abandoned run does; they no longer show the run before.
def test_a_delete_that_stops_a_run_keeps_its_figures(tmp_path):
    import secrets

    from pii_app.audit.keys import load_keyring
    from pii_app.jobs.jobs import Job, RunnerConfig, run_job
    from pii_app.pipeline import Pipeline
    from pii_app.settings import Settings
    from pii_app.store import store as store_mod
    from pii_app.store.store import Store

    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    root = tmp_path / "share"
    root.mkdir()
    for i in range(3):
        (root / f"f{i}.txt").write_text(f"contact x.person{i}@example.com please")
    job = Job.model_validate({"version": 1, "name": "d1",
                              "source": {"kind": "fs", "root": str(root)}})

    def run():
        return run_job(job, store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),
                       settings=Settings(provider="none", ocr=False),
                       config=RunnerConfig(60, 120, 300))

    def figures():
        row = next(s for s in store.scheduled_sources() if s["name"] == "d1")
        return sum(r["count"] for r in row["findings"])

    try:
        store.add_folder_source("d1", str(root), None, "admin", False)
        run()
        source_id = store.ensure_source("d1", "fs")
        assert figures() == 3
        (root / "f0.txt").write_text("contact x.person0@example.com and y.person0@example.org")
        real, commits = store.record_asset, []

        def record_asset(lease, asset, *args, **kwargs):
            result = real(lease, asset, *args, **kwargs)
            commits.append(1)
            if len(commits) == 1:
                store.delete_folder_source("d1", "admin")  # after the run's first commit
            return result

        store.record_asset = record_asset
        run()
        store.record_asset = real
        assert store.latest_run(source_id).error_code == "source_deleted"
        assert figures() == len(store.findings_for_source(source_id)) == 4
    finally:
        store.close()


# sap R18 (app check): a revoked name is refused 410 source_revoked on the folder route too, as
# on /v1/saved-sources, never an unhandled 500.
def test_the_folder_route_refuses_a_revoked_name_as_410(monkeypatch, tmp_path, share):  # noqa: F811
    with _client(monkeypatch, tmp_path) as client:
        body = {"name": "gone-share", "path": str(share)}
        assert client.post("/v1/folder-sources", json=body, headers=as_("admin")).status_code == 201
        assert client.post("/v1/sources/gone-share/revoke", headers=as_("admin")).status_code == 200
        again = client.post("/v1/folder-sources", json=body, headers=as_("admin"))
        assert (again.status_code, again.json()["detail"]) == (410, "source_revoked")


# sap R18 (user decision 2026-12-07, "keep the 409, explain it"): a deleted source that ran
# keeps its history and its name, refused with its own code on both routes; a source that
# never ran frees its name, and a live name is still source_name_taken.
def test_a_deleted_source_that_ran_keeps_its_name(monkeypatch, tmp_path, share):  # noqa: F811
    with _client(monkeypatch, tmp_path) as client:
        store = api.app.state.uploads.store
        for name in ("ran", "never-ran", "live"):
            assert client.post("/v1/folder-sources", json={"name": name, "path": str(share)},
                               headers=as_("admin")).status_code == 201
        for name in ("ran", "live"):
            source_id = store.ensure_source(name, "fs")
            _run_id, lease = store.start_run(source_id, {}, {}, stale_after_ms=60_000)
            assert lease is not None
        for name in ("ran", "never-ran"):
            assert client.delete(f"/v1/folder-sources/{name}", headers=as_("admin")).status_code == 204

        held = client.post("/v1/folder-sources", json={"name": "ran", "path": str(share)},
                           headers=as_("admin"))
        assert (held.status_code, held.json()["detail"]) == (409, "source_name_has_history")
        saved = client.post("/v1/saved-sources", headers=as_("admin"), json={
            "name": "ran", "kind": "fs", "settings": {"root": str(share)}})
        assert (saved.status_code, saved.json()["detail"]) == (409, "source_name_has_history")
        live = client.post("/v1/folder-sources", json={"name": "live", "path": str(share)},
                           headers=as_("admin"))
        assert (live.status_code, live.json()["detail"]) == (409, "source_name_taken")
        assert client.post("/v1/folder-sources", json={"name": "never-ran", "path": str(share)},
                           headers=as_("admin")).status_code == 201
        assert "ran" in sources(client)  # its history stays under its name
