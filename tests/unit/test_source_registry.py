"""web W23: the sources job files define, listed read-only with the schedule their scheduler
recorded; Scan Now for them while that scheduler runs; the on/off switch for a source saved
in the UI. Invented values only."""

import json

from test_folder_sources import _client, as_, share  # noqa: F401  (share is a fixture)

import pii_app.api.routes as api
from pii_app.api.sources import SCHEDULER_SEEN_MS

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
