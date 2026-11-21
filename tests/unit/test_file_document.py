"""web W33 (K6, K20): a file's text with its detections, for the side-by-side detection
viewer. Shapes by default; the original only for a reviewer who asks, recorded on the
scan's timeline. Invented values only."""

import pytest
from test_pdf_form_values import EMAIL as FORM_EMAIL
from test_pdf_form_values import form_pdf
from test_preview import EMAIL, NAMED, TXT, client, scanned  # noqa: F401

import pii_app.api.routes as api
from pii_app.audit.shape import SEPARATORS, shape_text


def document(client, scan_id, **params):  # noqa: F811
    [file] = [f for f in client.get(f"/v1/upload-scans/{scan_id}", headers=NAMED).json()["files"]]
    return client.get(f"/v1/upload-scans/{scan_id}/files/{file['id']}/document", params=params,
                      headers=NAMED)


def events(client, scan_id):  # noqa: F811
    return [(e["action"], e["actor"]) for e in
            client.get(f"/v1/upload-scans/{scan_id}", headers=NAMED).json()["events"]]


# web W33
def test_shape_text_keeps_offsets_and_lines_and_nothing_else():
    text = "Name: Alex Morgan\nEmail: a.b@example.com\tok"
    shaped = shape_text(text)
    assert len(shaped) == len(text)
    assert shaped.split("\n")[0] == "XXXX: XXXX XXXXXX"
    assert shaped.endswith("XXXXXXX.XXX XX")  # a tab becomes a space
    assert set(shaped) <= {"X", " ", "\n"} | SEPARATORS


# web W33, K1: by default every character of the document is a shape
def test_by_default_the_text_is_shapes_with_the_detections_in_place(client):  # noqa: F811
    scan_id = scanned(client)
    response = document(client, scan_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["original"] is False and body["unavailable_reason"] is None
    [section] = body["sections"]
    assert section["text"] == shape_text(TXT.decode())
    assert EMAIL not in response.text and "Alex" not in response.text and "98765" not in response.text
    spans = {s["entity"]: s for s in section["spans"]}
    assert {"EMAIL", "PHONE"} <= set(spans)
    email = spans["EMAIL"]
    assert TXT.decode()[email["start"]:email["end"]] == EMAIL
    assert (email["type_name"], email["category"], email["decision"]) == ("Email address", "pi", "redact")
    assert email["detectors"] and email["validation"]
    assert ("original_viewed", "alex") not in events(client, scan_id)  # shapes are not logged


# web W33, K6: the original, for a reviewer who asks, and recorded
def test_the_original_is_returned_on_request_and_recorded(client):  # noqa: F811
    scan_id = scanned(client)
    body = document(client, scan_id, original="true").json()
    assert body["original"] is True
    [section] = body["sections"]
    assert section["text"] == TXT.decode()
    assert ("original_viewed", "alex") in events(client, scan_id)


# web W33, K6, K18: a viewer sees shapes only
def test_a_viewer_cannot_see_the_original(client, monkeypatch):  # noqa: F811
    scan_id = scanned(client)
    monkeypatch.setattr(api.app.state, "api_roles", {"alex": "viewer"})
    refused = document(client, scan_id, original="true")
    assert (refused.status_code, refused.json()["detail"]) == (403, "role_required")
    assert document(client, scan_id).status_code == 200
    assert ("original_viewed", "alex") not in events(client, scan_id)


# web W33 (with W31): a PDF shows its page text and its form fields, each with its detections
def test_a_pdf_form_shows_its_page_and_form_sections(client):  # noqa: F811
    scan_id = scanned(client, files=(("form.pdf", form_pdf()),))
    body = document(client, scan_id, original="true").json()
    assert [s["locus"] for s in body["sections"]] == ["pdf/page/1", "pdf/page/1/form"]
    form = body["sections"][1]
    assert {"EMAIL", "PHONE"} <= {s["entity"] for s in form["spans"]}
    email = next(s for s in form["spans"] if s["entity"] == "EMAIL")
    assert form["text"][email["start"]:email["end"]] == FORM_EMAIL
    assert body["unplaced"] == []
    # web W34: the PDF copy is page images: black boxes on the page, form fields left out
    assert [s["output"] for s in body["sections"]] == ["boxes", "removed"]


@pytest.mark.parametrize(("name", "data", "reason"), [
    ("notes.xml", b"<note><email>alex.morgan@example.com</email></note>", "format_not_viewable"),
])
def test_formats_the_viewer_cannot_show_say_why(client, name, data, reason):  # noqa: F811
    scan_id = scanned(client, files=((name, data),))
    body = document(client, scan_id).json()
    assert (body["sections"], body["unavailable_reason"]) == ([], reason)


def test_a_document_after_the_files_are_deleted_says_so(client):  # noqa: F811
    scan_id = scanned(client)
    assert client.delete(f"/v1/upload-scans/{scan_id}/files", headers=NAMED).status_code == 200
    from test_upload_api import run_worker

    run_worker()
    body = document(client, scan_id, original="true").json()
    assert body["unavailable_reason"] == "files_deleted"
    assert ("original_viewed", "alex") not in events(client, scan_id)  # nothing was shown


def crashing_document_child(conn, *_args):
    import os

    os._exit(3)  # a parser bug or a bomb: the process dies


# web W33: parsing runs in the isolated child, never the API process
def test_a_child_that_dies_makes_the_source_unavailable(client, monkeypatch):  # noqa: F811
    from pii_app.transform import document as document_mod

    scan_id = scanned(client)
    monkeypatch.setattr(document_mod, "DOCUMENT_CHILD", crashing_document_child)
    body = document(client, scan_id).json()
    assert body["unavailable_reason"] == "source_unavailable"


def test_an_unknown_file_is_not_found(client):  # noqa: F811
    scan_id = scanned(client)
    missing = client.get(f"/v1/upload-scans/{scan_id}/files/nope/document", headers=NAMED)
    assert (missing.status_code, missing.json()["detail"]) == (404, "file_not_found")


# web W34: each detection says what the copy will write in its place, as Preview does
def test_each_detection_carries_what_the_copy_will_write(client):  # noqa: F811
    scan_id = scanned(client)
    spans = {s["entity"]: s for s in document(client, scan_id).json()["sections"][0]["spans"]}
    assert (spans["EMAIL"]["style"], spans["EMAIL"]["after"]) == ("label", "[EMAIL ADDRESS]")
    assert document(client, scan_id).json()["sections"][0]["output"] == "text"

    file_id = document(client, scan_id).json()["file_id"]
    client.put(f"/v1/upload-scans/{scan_id}/decisions/types/PHONE",
               json={"decision": "keep", "reason": "Helpline"}, headers=NAMED)
    body = client.get(f"/v1/upload-scans/{scan_id}/files/{file_id}/document",
                      params={"style": "asterisks"}, headers=NAMED)
    assert body.status_code == 200
    spans = {s["entity"]: s for s in body.json()["sections"][0]["spans"]}
    assert spans["EMAIL"]["after"] == "*" * len(EMAIL)  # built from the shape: nothing of the value
    assert (spans["PHONE"]["decision"], spans["PHONE"]["style"], spans["PHONE"]["after"],
            spans["PHONE"]["reason"]) == ("keep", None, None, "Helpline")
    assert EMAIL not in body.text


def test_an_unknown_style_is_refused(client):  # noqa: F811
    scan_id = scanned(client)
    assert document(client, scan_id, style="shout").status_code == 422
