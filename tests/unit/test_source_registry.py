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
        run_id, lease = store.start_run(source_id, {}, {}, stale_after_ms=60_000)
        assert lease is not None
        store.enqueue_event(lease, "new_findings", {"source": "revoked-finance"})

        result = client.post("/v1/sources/revoked-finance/revoke", headers=as_("admin"))

        assert result.status_code == 200
        assert result.json() == {"source": "revoked-finance", "status": "revoked",
                                 "results_hidden": True,
                                 "purge": "pending_retention_policy"}
        assert "revoked-finance" not in sources(client)
        assert store.source_id("revoked-finance") is None
        assert store.latest_run(source_id).status == "stopped"
        assert store.run_control(run_id) == ("stop", "admin-person")
        assert store.new_findings(run_id) == []
        assert store.claim_events(60_000, source_id=source_id) == []
        assert store.job_file_sources() == {}
        assert [row["kind"] for row in store.list_reports()] == ["record"]
        store.register_job_sources({source_id: SCHEDULE})
        assert store.job_file_sources() == {}
        try:
            store.ensure_source("revoked-finance", "fs")
        except StoreError as exc:
            assert exc.code == "source_revoked"
        else:
            raise AssertionError("revoked source was re-created")


def test_revocation_before_first_run_is_permanent_and_saved_delete_revokes(monkeypatch, tmp_path):
    with _client(monkeypatch, tmp_path) as client:
        store = api.app.state.uploads.store
        store.add_saved_source("never-scanned", "s4hana", None, "admin-person", False,
                               settings={"service": "A_BusinessPartner"},
                               credentials=b"encrypted-test-blob")
        deleted = client.delete("/v1/saved-sources/never-scanned", headers=as_("admin"))
        assert deleted.status_code == 204
        assert store.saved_source("never-scanned") is None
        assert client.post("/v1/sources/never-scanned/revoke",
                           headers=as_("admin")).status_code == 200
        with pytest.raises(StoreError, match="source_revoked"):
            store.ensure_source("never-scanned", "s4hana")
