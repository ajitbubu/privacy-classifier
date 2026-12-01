"""Scheduled sources for the Scans and Sources pages (web W22): the schedule comes from the
job the latest run used, and only its timing fields, never a path or secret-file name; a
failed latest run shows; values exclude suppressed ones. Invented values."""

import json

from test_overview import scheduled
from test_worker import env  # noqa: F401  (fixture)

from pii_app.api.sources import MINUTE_MS, list_sources


def test_a_source_with_its_schedule_counts_and_packs(env, tmp_path):  # noqa: F811
    store, _ = env
    source_id = scheduled(store, tmp_path)
    [view] = list_sources(store)["sources"]
    assert view["id"] == source_id and view["name"] == "share" and view["kind"] == "fs"
    assert view["status"] == "ok" and view["latest_run"]["status"] == "completed"
    assert view["assets_scanned"] == 1 and view["values"] >= 2
    assert view["risk"] == "high" and "GDPR" in view["packs"]
    assert view["schedule"] == {"interval_minutes": None, "hint": None, "watch": False,
                                "full_rescan_every": 7, "at": None}  # web W93
    assert view["next_run_ms"] is None  # run once: nothing repeats it


def test_no_path_from_the_job_is_returned(env, tmp_path):  # noqa: F811
    store, _ = env
    scheduled(store, tmp_path)
    text = json.dumps(list_sources(store))
    assert str(tmp_path) not in text and "root" not in text


def test_a_failed_run_and_the_next_run_of_a_served_job(env, tmp_path):  # noqa: F811
    store, _ = env
    source_id = scheduled(store, tmp_path)
    run_id, lease = store.start_run(source_id, {"interval_minutes": 60, "schedule_hint": "hourly",
                                                "source": {"root": "/secret/place"}}, {}, 60_000)
    store.finish_run(lease, "failed", {"error": "source_unreachable"}, error_code="source_unreachable")
    [view] = list_sources(store)["sources"]
    assert view["status"] == "failing" and view["latest_run"]["error_code"] == "source_unreachable"
    assert view["schedule"]["hint"] == "hourly"
    assert view["next_run_ms"] == view["latest_run"]["started_ms"] + 60 * MINUTE_MS
    assert "/secret/place" not in json.dumps(view)
