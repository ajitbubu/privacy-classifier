"""gap T74: Detection Preview before the scan. Synthetic values only."""

import json

from test_india_ids import valid_aadhaar
from test_preview import NAMED, client  # noqa: F401
from test_upload_api import upload

import pii_app.api.routes as api
from pii_app.transform import detection_preview as dp

EMAIL = "alex.morgan@example.com"
AADHAAR = valid_aadhaar()
LABELLED = valid_aadhaar("34567890123")
TEXT = f"Email: {EMAIL}\nref {AADHAAR} shipped\nAadhaar: {LABELLED}\n".encode()


def draft_with(client, name="notes.txt", data=TEXT):  # noqa: F811
    scan_id = client.post("/v1/upload-scans", json={"name": "Q3"}, headers=NAMED).json()["id"]
    assert upload(client, scan_id, name, data).status_code == 201
    [file] = client.get(f"/v1/upload-scans/{scan_id}", headers=NAMED).json()["files"]
    return scan_id, file["id"]


def url(scan_id, file_id):
    return f"/v1/upload-scans/{scan_id}/files/{file_id}/detection-preview"


def test_a_draft_file_is_previewed_as_shapes_with_the_levels_that_keep_each(client):  # noqa: F811
    scan_id, file_id = draft_with(client)
    response = client.post(url(scan_id, file_id), headers=NAMED)
    assert response.status_code == 200, response.text
    view = response.json()
    body = json.dumps(view)
    assert EMAIL not in body and AADHAAR not in body and LABELLED not in body  # web K1: shapes only
    assert view["unavailable_reason"] is None and view["sections"]
    email = next(c for c in view["candidates"] if c["entity"] == "EMAIL")
    assert email["kept"]["balanced"] and email["kept"]["broad"]
    assert email["source"] == "rules" and email["score"] is None and email["category"] == "pi"
    aadhaar = sorted((c for c in view["candidates"] if c["entity"] == "IN_AADHAAR"), key=lambda c: c["start"])
    # labelled, with its checksum: every level keeps it; no label: only Broad reports it
    kept = {tuple(sorted(c["kept"].items())) for c in aadhaar}
    assert kept == {(("balanced", True), ("broad", True), ("strict", True)),
                    (("balanced", False), ("broad", True), ("strict", False))}
    section = next(s for s in view["sections"] if s["segment_id"] == email["segment_id"])
    assert len(section["text"][email["start"]:email["end"]]) == len(EMAIL)  # offsets line up, one for one


def test_only_a_draft_is_previewed_and_only_its_own_files(client):  # noqa: F811
    scan_id, file_id = draft_with(client)
    assert client.post(url(scan_id, "nope"), headers=NAMED).status_code == 404
    assert client.post(f"/v1/upload-scans/{scan_id}/start", json={"pack": "GDPR"}, headers=NAMED).status_code == 200
    refused = client.post(url(scan_id, file_id), headers=NAMED)
    assert (refused.status_code, refused.json()["detail"]) == (409, "scan_not_draft")


def test_it_needs_a_reviewer():
    assert api.required_role("POST", "/v1/upload-scans/{scan_id}/files/{scan_file_id}/detection-preview") == "reviewer"


def test_a_long_place_is_refused_not_cut(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(dp, "MAX_PREVIEW_CHARS", 10)
    scan_id, file_id = draft_with(client)
    view = client.post(url(scan_id, file_id), headers=NAMED).json()
    assert (view["unavailable_reason"], view["candidates"], view["sections"]) == ("place_too_long_to_preview", [], [])


def test_a_detector_failure_is_an_error_never_zero_candidates(client, monkeypatch):  # noqa: F811
    from pii_app.schema import ScanError

    def broken(*_args, **_kwargs):
        raise ScanError("model_inference_failed")

    scan_id, file_id = draft_with(client)
    monkeypatch.setattr(dp.Pipeline, "scan_document_split", broken)
    failed = client.post(url(scan_id, file_id), headers=NAMED)
    assert (failed.status_code, failed.json()["detail"]) == (422, "model_inference_failed")
