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


# web W97: the design's Original File beside What We Detect, before the scan. A page format's
# first page comes back as a picture, its found values painted out on the server, each candidate
# placed on it; the picture is the original (K6), so the view is recorded. `original=true` leaves
# the values on it (web W95, values_viewed), and gives a text file's original text (K20).
def test_a_pdf_preview_has_its_page_with_each_candidate_placed(client):  # noqa: F811
    from test_file_document import events
    from test_page_view import inked, picture
    from test_redact_pdf import build, text_stream

    scan_id, file_id = draft_with(client, "letter.pdf", build([text_stream([f"Email: {EMAIL}"])]))
    response = client.post(url(scan_id, file_id), headers=NAMED)
    assert response.status_code == 200, response.text
    view = response.json()
    assert EMAIL not in response.text  # in the picture only, painted out
    page = view["page"]
    assert (page["page"], page["pages"], page["method"], page["unavailable_reason"]) == (1, 1, "pdf_native", None)
    email = next(c for c in view["candidates"] if c["entity"] == "EMAIL")
    assert email["rects"] and all(0 <= v <= 1 for rect in email["rects"] for v in rect)
    assert not any(inked(picture(page["before"]), rect) for rect in email["rects"])
    assert ("original_viewed", "alex") in events(client, scan_id)
    assert ("values_viewed", "alex") not in events(client, scan_id)

    shown = client.post(url(scan_id, file_id), params={"original": "true"}, headers=NAMED).json()
    email = next(c for c in shown["candidates"] if c["entity"] == "EMAIL")
    assert all(inked(picture(shown["page"]["before"]), rect) for rect in email["rects"])
    assert all("original" not in s for s in shown["sections"])  # the page shows it; no text
    assert ("values_viewed", "alex") in events(client, scan_id)


def test_a_text_preview_has_no_page_and_its_original_only_when_asked(client):  # noqa: F811
    from test_file_document import events

    scan_id, file_id = draft_with(client)
    view = client.post(url(scan_id, file_id), headers=NAMED).json()
    assert view["page"] is None and all("original" not in s for s in view["sections"])
    assert all(c["rects"] == [] for c in view["candidates"])
    assert ("original_viewed", "alex") not in events(client, scan_id)
    shown = client.post(url(scan_id, file_id), params={"original": "true"}, headers=NAMED).json()
    assert any(EMAIL in s["original"] for s in shown["sections"])
    assert ("original_viewed", "alex") in events(client, scan_id)


def test_a_shared_key_gets_no_page_and_no_original(client):  # noqa: F811
    from test_redact_pdf import build, text_stream

    scan_id, file_id = draft_with(client, "letter.pdf", build([text_stream([f"Email: {EMAIL}"])]))
    api.app.dependency_overrides[api.authenticate] = lambda: api.SHARED_KEY_ACTOR
    try:
        view = client.post(url(scan_id, file_id), headers=NAMED).json()
        assert view["candidates"] and view["page"]["unavailable_reason"] == "named_actor_required"
        assert view["page"]["before"] is None
        refused = client.post(url(scan_id, file_id), params={"original": "true"}, headers=NAMED)
        assert (refused.status_code, refused.json()["detail"]) == (403, "named_actor_required")
    finally:
        api.app.dependency_overrides.pop(api.authenticate)


# web W103 (the canvas's 02 page picker): every page of the file can be previewed, one at a time
def test_another_page_is_previewed_when_picked(client):  # noqa: F811
    from test_redact_pdf import build, text_stream

    pdf = build([text_stream(["Nothing here"]), text_stream([f"Email: {EMAIL}"])])
    scan_id, file_id = draft_with(client, "two.pdf", pdf)
    first = client.post(url(scan_id, file_id), headers=NAMED).json()
    assert (first["places"], first["place_index"]) == (["Page 1", "Page 2"], 0)
    assert not any(c["entity"] == "EMAIL" for c in first["candidates"])
    second = client.post(url(scan_id, file_id), params={"place": 1}, headers=NAMED).json()
    assert (second["place"], second["place_index"], second["page"]["page"]) == ("Page 2", 1, 2)
    assert any(c["entity"] == "EMAIL" for c in second["candidates"])
    assert EMAIL not in json.dumps(second)
    gone = client.post(url(scan_id, file_id), params={"place": 5}, headers=NAMED).json()
    assert gone["unavailable_reason"] == "place_not_found" and gone["candidates"] == []
