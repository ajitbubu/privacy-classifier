"""Controls on every row of the Scans page (web W92): a run whose worker is gone is listed as such
and stops at once; Stop turns a pause in hand into a stop; a queued source can be taken out of the
queue. Invented values only."""

from test_folder_sources import (  # noqa: F401  (fixtures and helpers)
    _client,
    as_,
    share,
)
from test_run_controls import every_file, folders  # noqa: F401  (autouse fixture, helper)
from test_worker import env  # noqa: F401  (fixture)

import pii_app.api.routes as api

STALE_MS = 120_000


def _run(store, share, started_by="alex"):  # noqa: F811
    """A running run holding its source's lease, as the worker leaves one it was killed in."""
    store.add_folder_source("share", str(share), None, started_by, scan_now=False)
    source_id = store.ensure_source("share", "fs")
    run_id, lease = store.start_run(source_id, {}, {}, STALE_MS, kind=None, started_by=started_by)
    assert lease is not None
    return source_id, run_id


def _later(store, minutes):
    real = store.clock
    store.clock = lambda: real() + minutes * 60_000


def _row(store, run_id):
    return next(r for r in store.source_runs(0)[0] if r["id"] == run_id)


# web W92: a run whose worker stopped heartbeating is listed as stale, and Stop ends it at once
# (nothing is left to read the request between files); its lease is freed for the next run
def test_a_run_whose_worker_is_gone_stops_at_once(env, share):  # noqa: F811
    store, _ = env
    source_id, run_id = _run(store, share)
    assert _row(store, run_id)["stale"] is False
    _later(store, 10)
    assert _row(store, run_id)["stale"] is True
    assert store.control_run(run_id, "stop", "sam", False) == "stopped"
    row = _row(store, run_id)
    assert (row["status"], row["stale"]) == ("stopped", False)
    _, lease = store.start_run(source_id, {}, {}, STALE_MS)
    assert lease is not None  # the next run takes the source at once
    assert _row(store, run_id)["status"] == "stopped"  # not overwritten as abandoned


# web W92: a pause or stop asked of a run whose worker then died does not wait forever
def test_a_request_left_on_a_dead_run_can_be_finished(env, share):  # noqa: F811
    store, _ = env
    _, run_id = _run(store, share)
    assert store.control_run(run_id, "pause", "sam", False) == "pause_requested"
    _later(store, 10)
    assert store.control_run(run_id, "stop", "sam", False) == "stopped"


# web W92: on a live run, Stop turns a pause in hand into a stop (read between files as before)
def test_stop_turns_a_pause_in_hand_into_a_stop(env, share):  # noqa: F811
    store, _ = env
    _, run_id = _run(store, share)
    assert store.control_run(run_id, "pause", "sam", False) == "pause_requested"
    assert store.control_run(run_id, "stop", "sam", False) == "stop_requested"
    assert _row(store, run_id)["control"] == "stop"
    assert store.control_run(run_id, "stop", "sam", False) == "stop_requested"  # asked already
    assert store.control_run(run_id, "pause", "sam", False) == "stop_requested"  # never undoes it


# web W92: a source waiting in the queue can be taken out of it, once; the event is recorded
def test_a_queued_source_can_be_taken_out_of_the_queue(env, share):  # noqa: F811
    store, _ = env
    store.add_folder_source("share", str(share), None, "alex", scan_now=True)
    assert [q["source"] for q in store.queued_sources()] == ["share"]
    assert store.cancel_source_request("share", "sam") is True
    assert store.queued_sources() == []
    assert store.cancel_source_request("share", "sam") is False  # nothing queued now
    assert store.cancel_source_request("nope", "sam") is False
    assert "scan_cancelled" in [e["action"] for e in store.source_events("share")]
    assert folders(store).run_once() is False  # nothing runs


# web W92: the API lists whether a run's worker is gone, and a reviewer takes their own request
# out of the queue (an admin anyone's)
def test_the_api_cancels_a_queued_source(monkeypatch, tmp_path, share):  # noqa: F811
    with _client(monkeypatch, tmp_path) as client:
        up = api.app.state.uploads
        up.store.add_folder_source("share", str(share), None, "alex", scan_now=True)
        url = "/v1/saved-sources/share/scan"
        assert client.delete(url, headers=as_("viewer")).status_code == 403
        refused = client.delete(url, headers=as_("reviewer"))  # not the reviewer's request
        assert (refused.status_code, refused.json()["detail"]) == (403, "owner_required")
        assert client.delete(url, headers=as_("admin")).status_code == 204
        gone = client.delete(url, headers=as_("admin"))
        assert (gone.status_code, gone.json()["detail"]) == (404, "not_queued")
        up.store.request_folder_scan("share", "reviewer-person")
        assert client.delete(url, headers=as_("reviewer")).status_code == 204


# web W92: every listed run says whether its worker is gone
def test_the_api_lists_a_dead_run_as_stale(monkeypatch, tmp_path, share):  # noqa: F811
    with _client(monkeypatch, tmp_path) as client:
        up = api.app.state.uploads
        _, run_id = _run(up.store, share)
        _later(up.store, 10)
        [run] = client.get("/v1/source-runs", headers=as_("viewer")).json()["runs"]
        assert (run["id"], run["stale"]) == (run_id, True)
        done = client.post(f"/v1/source-runs/{run_id}/control", json={"action": "stop"},
                           headers=as_("admin"))
        assert (done.status_code, done.json()) == (200, {"state": "stopped"})
