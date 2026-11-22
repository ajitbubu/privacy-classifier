"""A scan's timeline (PRD S7, V7; web W4): every start, pause, resume, stop and rescan is
recorded with who asked and when, and how each request ended. Invented values only."""

import pytest
from test_preview import NAMED, client, scanned  # noqa: F401 (client is a fixture)
from test_worker import EMAIL_TEXT, _control_after_first_batch, env, make_scan, make_worker  # noqa: F401

from pii_app.store.store import StoreError


def timeline(store, scan_id):
    return [(e["action"], e["actor"]) for e in store.scan_events(scan_id)]


# PRD S7: a pause and a resume, each with its actor, and the worker's pause in between.
def test_pause_and_resume_are_recorded_with_who_asked(env, monkeypatch):  # noqa: F811
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    _control_after_first_batch(store, scan_id, "pause", monkeypatch)
    make_worker(store, storage).run_once()
    monkeypatch.undo()
    store.request_control(scan_id, "resume", "arjun")
    make_worker(store, storage).run_once()

    assert timeline(store, scan_id) == [
        ("started", None),           # make_scan queues without an actor
        ("pause_requested", None),   # requested inside the worker by the test helper
        ("paused", None),            # the worker finished the file in hand
        ("resumed", "arjun"),
        ("completed", None),
    ]
    times = [e["at_ms"] for e in store.scan_events(scan_id)]
    assert times == sorted(times)


# PRD S7, web K3: a stop shows who asked and that the scan then stopped; a rescan of the
# files it left is recorded too.
def test_stop_and_rescan_of_the_remaining_files_are_recorded(env, monkeypatch):  # noqa: F811
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    real = store.add_file_batch

    def save_then_stop(*args, **kwargs):
        result = real(*args, **kwargs)
        if store.get_scan(scan_id)["state"] == "running":
            store.request_control(scan_id, "stop", "meera")
        return result

    monkeypatch.setattr(store, "add_file_batch", save_then_stop)
    make_worker(store, storage).run_once()
    monkeypatch.undo()
    store.requeue_scan(scan_id, {"pack": "DPDP_INDIA"}, "cfg", only_not_scanned=True, actor="meera")
    make_worker(store, storage).run_once()

    assert timeline(store, scan_id) == [
        ("started", None), ("stop_requested", "meera"), ("stopped", None),
        ("rescan_remaining", "meera"), ("completed", None)]


# PRD S7: a queued scan is cancelled at once, a paused one stopped at once, by the person.
def test_cancel_and_stop_without_a_worker_are_recorded_at_once(env):  # noqa: F811
    store, storage = env
    queued = make_scan(store, storage, [EMAIL_TEXT])
    assert store.request_control(queued, "stop", "priya") == "stopped"
    assert timeline(store, queued)[-1] == ("cancelled", "priya")

    paused = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    with store.engine.begin() as conn:  # a scan already paused by its worker
        from pii_app.store.store import scans
        conn.execute(scans.update().where(scans.c.id == paused).values(state="paused"))
    assert store.request_control(paused, "stop", "arjun") == "stopped"
    assert timeline(store, paused)[-1] == ("stopped", "arjun")


def test_an_unknown_event_is_refused(env):  # noqa: F811
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT])
    with pytest.raises(StoreError) as error, store.engine.begin() as conn:
        store._event(conn, scan_id, "deleted_everything", "priya")
    assert error.value.code == "invalid_event"


# PRD V7: the scan view carries the timeline, with the signed-in person as the actor.
def test_the_api_records_the_signed_in_actor_and_returns_the_timeline(client):  # noqa: F811
    scan_id = scanned(client)
    response = client.post(f"/v1/upload-scans/{scan_id}/rescan", json={"mode": "strict"}, headers=NAMED)
    assert response.status_code == 200, response.text
    events = client.get(f"/v1/upload-scans/{scan_id}", headers=NAMED).json()["events"]
    assert [(e["action"], e["actor"]) for e in events] == [
        ("started", "alex"), ("completed", None), ("rescan", "alex")]
    assert all(isinstance(e["at_ms"], int) for e in events)


# Review of PR #9: choosing the redaction style and deleting the files are on the timeline,
# with who did it
def test_the_redaction_style_and_file_deletion_are_recorded(client):  # noqa: F811
    scan_id = scanned(client)
    assert client.put(f"/v1/upload-scans/{scan_id}/redaction-style", json={"style": "blackout"},
                      headers=NAMED).status_code == 200
    assert client.delete(f"/v1/upload-scans/{scan_id}/files", headers=NAMED).status_code == 200
    events = client.get(f"/v1/upload-scans/{scan_id}", headers=NAMED).json()["events"]
    assert [(e["action"], e["actor"]) for e in events][-2:] == [
        ("redaction_style_set", "alex"), ("files_deleted", "alex")]
