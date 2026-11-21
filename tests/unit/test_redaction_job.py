"""web W32 (K19): detection and redaction are separate. A scan detects with its
configuration; its redaction job chooses the style afterwards. Invented values only."""

from test_preview import NAMED, client, preview, redacted_text, start_with  # noqa: F401
from test_upload_api import run_worker

import pii_app.api.routes as api


def style_url(scan_id: str) -> str:
    return f"/v1/upload-scans/{scan_id}/redaction-style"


def detected(client):  # noqa: F811
    scan_id, started = start_with(client, {"pack": "GDPR"})  # no style: detection only
    assert started.status_code == 200
    run_worker()
    return scan_id


# web W32
def test_the_redaction_job_sets_the_style_after_detection(client):  # noqa: F811
    scan_id = detected(client)
    assert client.get(f"/v1/upload-scans/{scan_id}", headers=NAMED).json()["config"]["style"] == "label"
    response = client.put(style_url(scan_id), json={
        "style": "asterisks", "style_options": {"asterisk_char": "#", "asterisk_fixed": True}},
        headers=NAMED)
    assert response.status_code == 200, response.text
    config = response.json()["config"]
    assert (config["style"], config["style_options"]["asterisk_char"]) == ("asterisks", "#")
    assert config["pack"] == "GDPR"  # the detection settings are kept

    seen = preview(client, scan_id)  # the job's style is the preview's default
    assert {row["after"] for row in seen["rows"]} == {"#####"}
    _seen, body = redacted_text(client, scan_id, "asterisks")
    assert body == "Name: Alex Morgan\nEmail: #####\nPhone: #####\n"


# web W32: options changed after a preview make its approval stale
def test_a_style_changed_after_the_preview_asks_to_preview_again(client):  # noqa: F811
    scan_id = detected(client)
    seen = preview(client, scan_id)
    assert client.put(style_url(scan_id), json={"style": "label", "style_options": {
        "label_brackets": "curly"}}, headers=NAMED).status_code == 200
    stale = client.post(f"/v1/upload-scans/{scan_id}/approve",
                        json={"style": "label", "hashes": seen["hashes"], "confirm": True},
                        headers=NAMED)
    assert stale.status_code == 409
    assert stale.json()["detail"] == {"code": "approval_stale", "changed": ["config"]}


# web W32
def test_the_style_is_set_only_on_a_finished_scan_with_no_redaction_running(client):  # noqa: F811
    draft = client.post("/v1/upload-scans", json={"name": "Q3"}, headers=NAMED).json()["id"]
    refused = client.put(style_url(draft), json={"style": "label"}, headers=NAMED)
    assert (refused.status_code, refused.json()["detail"]) == (409, "invalid_transition")

    scan_id = detected(client)
    unknown = client.put(style_url(scan_id), json={"style": "shout"}, headers=NAMED)
    assert (unknown.status_code, unknown.json()["detail"]) == (422, "unknown_style")
    keyed = client.put(style_url(scan_id), json={"style": "hash"}, headers=NAMED)
    assert (keyed.status_code, keyed.json()["detail"]) == (409, "pseudonym_key_not_configured")

    seen = preview(client, scan_id)
    assert client.post(f"/v1/upload-scans/{scan_id}/approve", json={
        "style": "label", "hashes": seen["hashes"], "confirm": True}, headers=NAMED).status_code == 202
    busy = client.put(style_url(scan_id), json={"style": "blackout"}, headers=NAMED)
    assert (busy.status_code, busy.json()["detail"]) == (409, "redaction_in_progress")
    api.app.state.uploads.redactions.run_once()
    assert client.put(style_url(scan_id), json={"style": "blackout"},
                      headers=NAMED).status_code == 200


# web W32: setting the style is an audited reviewer action, like a decision
def test_setting_the_style_needs_a_reviewer():
    assert api.required_role("PUT", "/v1/upload-scans/{scan_id}/redaction-style") == "reviewer"
