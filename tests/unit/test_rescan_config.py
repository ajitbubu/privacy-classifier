"""Scan again with a different configuration, without uploading again (web W30; PRD C10). What
to look for is new; how values are written when redacted stays the scan's (web K19: the
redaction job chooses it). Invented values only."""

from test_preview import EMAIL, NAMED, TXT, client, scanned  # noqa: F401
from test_upload_api import run_worker

import pii_app.api.routes as api


def entities(client, scan_id):  # noqa: F811
    results = client.get(f"/v1/upload-scans/{scan_id}/results", headers=NAMED).json()
    return {t["entity"] for t in results["by_type"]}


# web W30 (PRD C10): the same files, other data types and confidence; the style is kept
def test_a_scan_runs_again_with_other_settings(client):  # noqa: F811
    scan_id = scanned(client)
    assert {"EMAIL", "PHONE"} <= entities(client, scan_id)
    again = client.post(f"/v1/upload-scans/{scan_id}/rescan", headers=NAMED, json={"config": {
        "pack": "GDPR", "data_types": ["EMAIL"], "mode": "balanced", "style": "blackout"}})
    assert again.status_code == 200, again.text
    config = api.app.state.uploads.store.get_scan(scan_id)["config"]
    assert (config["data_types"], config["mode"], config["style"]) == (["EMAIL"], "balanced", "label")
    run_worker()
    assert entities(client, scan_id) == {"EMAIL"}
    events = [e["action"] for e in client.get(f"/v1/upload-scans/{scan_id}", headers=NAMED).json()["events"]]
    assert "rescan" in events
    strict = client.post(f"/v1/upload-scans/{scan_id}/rescan", headers=NAMED, json={"config": {
        "pack": "GDPR", "mode": "strict"}})
    assert strict.status_code == 200, strict.text
    config = api.app.state.uploads.store.get_scan(scan_id)["config"]
    assert (config["data_types"], config["mode"], config["style"]) == (None, "strict", "label")


def test_a_new_configuration_is_checked_as_at_start(client):  # noqa: F811
    scan_id = scanned(client)
    url = f"/v1/upload-scans/{scan_id}/rescan"
    unknown = client.post(url, headers=NAMED, json={"config": {"pack": "GDPR", "data_types": ["NOPE"]}})
    assert unknown.status_code == 422
    both = client.post(url, headers=NAMED, json={"mode": "strict", "config": {"pack": "GDPR"}})
    assert (both.status_code, both.json()["detail"]) == (422, "mode_not_allowed_with_config")
    only = client.post(url, headers=NAMED, json={"only": "not_scanned", "config": {"pack": "GDPR"}})
    assert (only.status_code, only.json()["detail"]) == (422, "mode_not_allowed_with_only")
    assert api.app.state.uploads.store.get_scan(scan_id)["state"] == "completed"  # unchanged


assert TXT and EMAIL
