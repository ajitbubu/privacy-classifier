"""Scan schedules on saved sources (web W93): stored with when they were saved, due at each scan
time (a missed one once), off when switched off; set from the Sources page and listed with the
next scan. Invented values only."""

from datetime import datetime
from zoneinfo import ZoneInfo

from test_folder_sources import (  # noqa: F401  (fixtures and helpers)
    _client,
    as_,
    share,
)
from test_worker import env  # noqa: F401  (fixture)

import pii_app.api.routes as api

NY = "America/New_York"
DAILY_2AM = {"start": "2026-12-02T02:00", "repeat": "days", "every": 1, "days": None, "tz": NY}


def ms(text: str) -> int:
    return int(datetime.fromisoformat(text).replace(tzinfo=ZoneInfo(NY)).timestamp() * 1000)


def at(store, text):
    store.clock = lambda: ms(text)


def add(store, share, schedule=DAILY_2AM):  # noqa: F811
    return store.add_saved_source("share", "fs", None, "alex", False, root=str(share),
                                  schedule=schedule)


# web W93: due at the schedule's first scan, not before; after a scan, at the next one
def test_a_scheduled_source_is_due_at_each_scan_time(env, share):  # noqa: F811
    store, _ = env
    at(store, "2026-12-01T09:00")
    add(store, share)
    assert store.saved_source("share")["schedule"]["set_ms"] == ms("2026-12-01T09:00")
    at(store, "2026-12-02T01:59")
    assert store.claim_folder_scan() is None
    at(store, "2026-12-02T02:00")
    assert store.claim_folder_scan()["name"] == "share"  # records the attempt
    at(store, "2026-12-02T09:00")
    assert store.claim_folder_scan() is None
    at(store, "2026-12-05T08:00")  # three missed: one scan, then the schedule goes on
    assert store.claim_folder_scan()["name"] == "share"
    assert store.claim_folder_scan() is None


# web W93: a start already past when saved does not scan at once: the next scan after saving
def test_a_start_in_the_past_waits_for_its_next_scan(env, share):  # noqa: F811
    store, _ = env
    at(store, "2026-12-03T09:00")
    add(store, share)
    assert store.claim_folder_scan() is None
    at(store, "2026-12-04T02:00")
    assert store.claim_folder_scan()["name"] == "share"


# web W93: switched off, a schedule is never due (Scan Now still runs the source)
def test_a_schedule_switched_off_is_never_due(env, share):  # noqa: F811
    store, _ = env
    at(store, "2026-12-01T09:00")
    add(store, share)
    store.set_schedule_on("share", False, "sam")
    at(store, "2026-12-09T09:00")
    assert store.claim_folder_scan() is None


# web W93: Schedule on the Sources page sets one, or an interval, or none; saved again unchanged
# it keeps when it was saved
def test_the_schedule_is_set_on_its_own(env, share):  # noqa: F811
    store, _ = env
    at(store, "2026-12-01T09:00")
    add(store, share, schedule=None)
    assert store.set_scan_schedule("share", schedule=DAILY_2AM, interval_minutes=None, actor="sam")
    row = store.saved_source("share")
    assert (row["schedule"]["repeat"], row["interval_minutes"]) == ("days", None)
    at(store, "2026-12-01T10:00")
    store.set_scan_schedule("share", schedule=dict(DAILY_2AM), interval_minutes=None, actor="sam")
    assert store.saved_source("share")["schedule"]["set_ms"] == ms("2026-12-01T09:00")
    store.set_scan_schedule("share", schedule=None, interval_minutes=60, actor="sam")
    row = store.saved_source("share")
    assert (row["schedule"], row["interval_minutes"]) == (None, 60)
    assert not store.set_scan_schedule("nope", schedule=None, interval_minutes=None, actor="sam")
    assert "schedule_changed" in [e["action"] for e in store.source_events("share")]


# web W93: the API sets a schedule (an admin's, as a source's settings are), refuses one that
# cannot run or that comes with an interval, and lists the next scan
def test_the_api_sets_and_lists_a_schedule(monkeypatch, tmp_path, share):  # noqa: F811
    with _client(monkeypatch, tmp_path) as client:
        up = api.app.state.uploads
        at(up.store, "2026-12-01T09:00")
        up.store.add_folder_source("share", str(share), None, "alex", scan_now=False)
        url = "/v1/saved-sources/share/scan-schedule"
        body = {"schedule": {"start": "2026-12-02T02:00", "repeat": "weeks", "every": 1,
                             "days": [0, 2], "tz": NY}}
        assert client.put(url, json=body, headers=as_("reviewer")).status_code == 403
        done = client.put(url, json=body, headers=as_("admin"))
        assert done.status_code == 200, done.text
        assert done.json()["next_scan_ms"] == ms("2026-12-02T02:00")  # a Wednesday
        both = {**body, "interval_minutes": 60}
        assert client.put(url, json=both, headers=as_("admin")).status_code == 422
        bad = {"schedule": {**body["schedule"], "tz": "Mars/Olympus"}}
        assert client.put(url, json=bad, headers=as_("admin")).status_code == 422
        assert client.put("/v1/saved-sources/nope/scan-schedule", json=body,
                          headers=as_("admin")).status_code == 404
        up.store.ensure_source("share", "fs")  # listed once it has a sources row
        listed = client.get("/v1/sources", headers=as_("viewer")).json()["sources"]
        [view] = [s for s in listed if s["name"] == "share"]
        assert view["schedule"]["at"]["days"] == [0, 2]
        assert view["next_run_ms"] == ms("2026-12-02T02:00")
        cleared = client.put(url, json={"schedule": None, "interval_minutes": None},
                             headers=as_("admin"))
        assert (cleared.status_code, cleared.json()["next_scan_ms"]) == (200, None)
