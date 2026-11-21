"""Active scanning time (PRD P3, P8; web W5): paused time is not counted. A worker's segment
starts when it takes the scan and is added in when it lets it go. Invented values only."""

from test_preview import NAMED, client, scanned  # noqa: F401 (client is a fixture)
from test_worker import EMAIL_TEXT, env, make_scan  # noqa: F401


class Clock:
    def __init__(self, ms: int):
        self.ms = ms

    def __call__(self) -> int:
        return self.ms


# PRD P3, P8: two working segments with a long pause between them.
def test_paused_time_is_not_active_time(env):  # noqa: F811
    store, storage = env
    clock = store.clock = Clock(1_000)
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])

    scan, lease = store.claim_next_scan({}, 60_000)
    assert scan["segment_started_ms"] == 1_000 and scan["active_ms"] == 0
    clock.ms = 5_000
    store.request_control(scan_id, "pause")
    store.release_scan(lease, scan_id, "paused")
    paused = store.get_scan(scan_id)
    assert (paused["active_ms"], paused["segment_started_ms"]) == (4_000, None)

    clock.ms = 900_000  # fifteen minutes paused
    store.request_control(scan_id, "resume")
    _scan, lease = store.claim_next_scan({}, 60_000)
    clock.ms = 903_000
    store.release_scan(lease, scan_id, "completed")
    done = store.get_scan(scan_id)
    assert done["active_ms"] == 7_000  # 4 s + 3 s, not the 902 s on the wall clock
    assert (done["started_ms"], done["finished_ms"]) == (1_000, 903_000)


# PRD P8: a full rescan times itself afresh; scanning the files a stop left adds on.
def test_a_full_rescan_restarts_the_clock_and_the_remaining_files_add_on(env):  # noqa: F811
    store, storage = env
    clock = store.clock = Clock(0)
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    _scan, lease = store.claim_next_scan({}, 60_000)
    clock.ms = 2_000
    store.release_scan(lease, scan_id, "stopped")  # the second file is left unscanned
    assert store.get_scan(scan_id)["active_ms"] == 2_000

    store.requeue_scan(scan_id, {"pack": "DPDP_INDIA"}, "cfg", only_not_scanned=True)
    _scan, lease = store.claim_next_scan({}, 60_000)
    clock.ms = 3_500
    store.release_scan(lease, scan_id, "completed")
    assert store.get_scan(scan_id)["active_ms"] == 3_500

    store.requeue_scan(scan_id, {"pack": "DPDP_INDIA"}, "cfg")
    assert store.get_scan(scan_id)["active_ms"] == 0


# PRD P3: the scan view carries the active time for the UI.
def test_the_scan_view_has_the_active_time(client):  # noqa: F811
    scan_id = scanned(client)
    view = client.get(f"/v1/upload-scans/{scan_id}", headers=NAMED).json()
    assert view["active_ms"] >= 0 and view["segment_started_ms"] is None  # finished
