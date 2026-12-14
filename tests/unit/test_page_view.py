"""web W40 (K6): one page of an image or PDF as it looks, detected values painted out on the
server and placed by the writers' own code, beside the page as the copy will hold it.
Reviewers and admins only, recorded. Needs the Tesseract binary for images; invented values."""

import base64
import io
import json
import shutil
from pathlib import Path

import pytest
from PIL import Image
from test_file_document import events
from test_preview import EMAIL, NAMED, client, scanned, upload  # noqa: F401
from test_redact_image import PHONE, encoded, page
from test_redact_pdf import build, text_stream

import pii_app.api.routes as api
from pii_app.audit.keys import KeyRing
from pii_app.pipeline import Pipeline
from pii_app.schema import ScanError
from pii_app.settings import Settings
from pii_app.transform import pages as module
from pii_app.transform.redact import RedactionError
from pii_app.worker import ScanWorker

needs_tesseract = pytest.mark.skipif(shutil.which("tesseract") is None,
                                     reason="the Tesseract binary is not installed")


@pytest.fixture
def ocr_on(monkeypatch):
    """The page is read again as the worker read it: OCR on, Tesseract, its default language."""
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setenv("PII_OCR", "on")
    monkeypatch.delenv("PII_OCR_ENGINE", raising=False)
    monkeypatch.delenv("PII_OCR_LANG", raising=False)


def scanned_with_ocr(client, files):  # noqa: F811
    scan_id = client.post("/v1/upload-scans", json={"name": "Q3"}, headers=NAMED).json()["id"]
    for name, body in files:
        assert upload(client, scan_id, name, body).status_code == 201
    client.post(f"/v1/upload-scans/{scan_id}/start", json={"pack": "GDPR", "style": "label"},
                headers=NAMED)
    up = api.app.state.uploads
    ScanWorker(up.store, up.storage, Pipeline(), KeyRing("k1", {"k1": b"k" * 32}),
               Settings(provider="none", ocr=True, file_timeout_seconds=60),
               poll_seconds=0.1).run_once()
    return scan_id


def file_id(client, scan_id):  # noqa: F811
    [file] = client.get(f"/v1/upload-scans/{scan_id}", headers=NAMED).json()["files"]
    return file["id"]


def page_of(client, scan_id, number=1, **params):  # noqa: F811
    return client.get(f"/v1/upload-scans/{scan_id}/files/{file_id(client, scan_id)}/pages/{number}",
                      params=params, headers=NAMED)


def picture(b64: str) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")


def centre(image: Image.Image, rect) -> tuple[int, int, int]:
    x = (rect[0] + rect[2]) / 2 * image.width
    y = (rect[1] + rect[3]) / 2 * image.height
    return image.getpixel((int(x), int(y)))


def dark(rgb) -> bool:
    return max(rgb) < 80


def light(rgb) -> bool:
    return min(rgb) > 200


# web W40, K1: each detection is placed, its value painted out before it leaves the server
@needs_tesseract
def test_an_image_page_has_its_detections_placed_and_painted_out(client, ocr_on):  # noqa: F811
    scan_id = scanned_with_ocr(client, [("record.png", encoded(page()))])
    response = page_of(client, scan_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["unavailable_reason"] is None
    assert (body["pages"], body["page"], body["method"]) == (1, 1, "image_ocr")
    for raw in (EMAIL, "alex.morgan", "98765", "Morgan"):
        assert raw not in response.text  # shapes and positions only
    found = {d["entity"]: d for d in body["detections"]}
    assert {"EMAIL", "PHONE"} <= set(found)
    email = found["EMAIL"]
    assert email["shape"] == "XXXX.XXXXXX@XXXXXXX.XXX" and email["decision"] == "redact"
    assert all(0 <= v <= 1 for rect in email["rects"] for v in rect)
    before, after = picture(body["before"]), picture(body["after"])
    for rect in email["rects"]:
        assert light(centre(before, rect))  # painted out on the server
        assert dark(centre(after, rect))  # the copy's black box
    # what the writer redacts lists the detections it covers
    assert any(email["occurrence_id"] in r["occurrence_ids"] for r in body["redactions"])
    assert ("original_viewed", "alex") in events(client, scan_id)


# web W40: a kept value is not blacked out in the copy, and is still not shown
@needs_tesseract
def test_a_kept_value_is_left_as_is_and_still_painted_out(client, ocr_on):  # noqa: F811
    scan_id = scanned_with_ocr(client, [("record.png", encoded(page()))])
    assert client.put(f"/v1/upload-scans/{scan_id}/decisions/types/EMAIL",
                      json={"decision": "keep", "reason": "Shared inbox"},
                      headers=NAMED).status_code == 200
    body = page_of(client, scan_id).json()
    email = next(d for d in body["detections"] if d["entity"] == "EMAIL")
    assert email["decision"] == "keep"
    after = picture(body["after"])
    for rect in email["rects"]:
        assert light(centre(after, rect))
    assert not any(email["occurrence_id"] in r["occurrence_ids"] for r in body["redactions"])


# web W40: a PDF page read as text is placed with PDFium's characters; its form values are
# not on the page and are listed, not dropped
def test_a_pdf_page_read_as_text(client):  # noqa: F811
    pdf = build([text_stream([f"Email: {EMAIL}", f"Phone: {PHONE}"])])
    scan_id = scanned(client, [("letter.pdf", pdf)])
    response = page_of(client, scan_id)
    body = response.json()
    assert body["unavailable_reason"] is None, body
    assert body["method"] == "pdf_native" and body["pages"] == 1
    assert EMAIL not in response.text
    email = next(d for d in body["detections"] if d["entity"] == "EMAIL")
    before, after = picture(body["before"]), picture(body["after"])
    for rect in email["rects"]:
        assert light(centre(before, rect)) and dark(centre(after, rect))
    assert page_of(client, scan_id, 2).json()["unavailable_reason"] == "page_not_found"


def inked(image: Image.Image, rect) -> bool:
    """Some dark pixel inside the box: the value's own text is there."""
    w, h = image.size
    box = image.crop((int(rect[0] * w), int(rect[1] * h), int(rect[2] * w), int(rect[3] * h))).convert("L")
    return box.getextrema()[0] < 100


# web W95 (K1 departure): a reviewer who asks gets the page with its found values as the file
# has them; the copy still blacks out what is redacted, and a kept value is left as it is
def test_the_values_are_shown_only_when_asked_and_recorded(client):  # noqa: F811
    pdf = build([text_stream([f"Email: {EMAIL}", f"Phone: {PHONE}"])])
    scan_id = scanned(client, [("letter.pdf", pdf)])
    masked = page_of(client, scan_id).json()
    email = next(d for d in masked["detections"] if d["entity"] == "EMAIL")
    assert not any(inked(picture(masked["before"]), rect) for rect in email["rects"])
    assert ("values_viewed", "alex") not in events(client, scan_id)

    response = page_of(client, scan_id, values="true")
    body = response.json()
    assert body["unavailable_reason"] is None, body
    assert EMAIL not in response.text  # in the picture only, never as text
    email = next(d for d in body["detections"] if d["entity"] == "EMAIL")
    assert email["shape"] == "XXXX.XXXXXX@XXXXXXX.XXX"
    before, after = picture(body["before"]), picture(body["after"])
    for rect in email["rects"]:
        assert inked(before, rect)  # the value as the file has it
        assert dark(centre(after, rect))  # the copy's black box
    assert ("values_viewed", "alex") in events(client, scan_id)

    assert client.put(f"/v1/upload-scans/{scan_id}/decisions/types/EMAIL",
                      json={"decision": "keep", "reason": "Shared inbox"},
                      headers=NAMED).status_code == 200
    kept = page_of(client, scan_id, values="true").json()
    email = next(d for d in kept["detections"] if d["entity"] == "EMAIL")
    assert all(inked(picture(kept["after"]), rect) for rect in email["rects"])  # left as it is


# web W40, K6: the page is the original: reviewers and admins only, named
def test_a_viewer_or_a_shared_key_cannot_see_the_page(client, monkeypatch):  # noqa: F811
    scan_id = scanned(client, [("letter.pdf", build([text_stream([f"Email: {EMAIL}"])]))])
    monkeypatch.setattr(api.app.state, "api_roles", {"alex": "viewer"})
    refused = page_of(client, scan_id)
    assert (refused.status_code, refused.json()["detail"]) == (403, "role_required")
    refused = page_of(client, scan_id, values="true")  # web W95: nor its values
    assert (refused.status_code, refused.json()["detail"]) == (403, "role_required")
    api.app.dependency_overrides[api.authenticate] = lambda: api.SHARED_KEY_ACTOR
    try:
        refused = page_of(client, scan_id)
        assert (refused.status_code, refused.json()["detail"]) == (403, "named_actor_required")
    finally:
        api.app.dependency_overrides.pop(api.authenticate)
    assert ("original_viewed", "alex") not in events(client, scan_id)
    assert ("values_viewed", "alex") not in events(client, scan_id)


# web W40: text formats keep the line-by-line view; nothing is recorded
def test_a_text_file_has_no_page(client):  # noqa: F811
    scan_id = scanned(client)
    body = page_of(client, scan_id).json()
    assert body["unavailable_reason"] == "format_not_viewable_as_page"
    assert ("original_viewed", "alex") not in events(client, scan_id)
    assert client.get(f"/v1/upload-scans/{scan_id}/files/{file_id(client, scan_id)}/pages/0",
                      headers=NAMED).status_code == 422


# web W109: a WebP image is shown as its page for review, its detections placed and painted
# out; web W122: with its copy as the writer draws it (BMP and GIF alike), no longer scan only
@needs_tesseract
def test_a_webp_image_is_shown_as_its_page_with_its_copy(client, ocr_on):  # noqa: F811
    scan_id = scanned_with_ocr(client, [("record.webp", encoded(page(), "WEBP", lossless=True))])
    body = page_of(client, scan_id).json()
    assert body["unavailable_reason"] is None and body["after_reason"] is None
    assert (body["pages"], body["method"]) == (1, "image_ocr")
    for raw in (EMAIL, "alex.morgan", "98765"):
        assert raw not in json.dumps(body)
    email = next(d for d in body["detections"] if d["entity"] == "EMAIL")
    before, after = picture(body["before"]), picture(body["after"])
    for rect in email["rects"]:
        assert light(centre(before, rect))  # painted out on the server
        assert dark(centre(after, rect))  # the copy's black box
    assert any(email["occurrence_id"] in r["occurrence_ids"] for r in body["redactions"])
    assert ("original_viewed", "alex") in events(client, scan_id)


# web W109, W110: an iPhone photo is shown as its page (the `heic` extra), its copy as the
# JPEG writer draws it
@needs_tesseract
def test_a_heic_photo_is_shown_as_its_page(client, ocr_on):  # noqa: F811
    pytest.importorskip("pi_heif")
    data = (Path(__file__).parent.parent / "fixtures" / "photo.heic").read_bytes()
    scan_id = scanned_with_ocr(client, [("IMG_0001.heic", data)])
    body = page_of(client, scan_id).json()
    assert body["unavailable_reason"] is None and body["after_reason"] is None
    phone = next(d for d in body["detections"] if d["entity"] == "PHONE")
    assert phone["rects"] and "555-123-4567" not in json.dumps(body)
    before, after = picture(body["before"]), picture(body["after"])
    assert all(light(centre(before, rect)) for rect in phone["rects"])
    assert all(dark(centre(after, rect)) for rect in phone["rects"])


# web W109: without the extra a HEIC page fails with its reason, never an empty page
def test_a_heic_page_without_the_extra_is_a_reason(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "pi_heif", None)
    data = (Path(__file__).parent.parent / "fixtures" / "photo.heic").read_bytes()
    with pytest.raises(ScanError) as error:
        module.render_page(data, ".heic", 1, [], [], None)
    assert error.value.code == "format_extra_missing"


# web W40: a page that reads differently now is not shown, never guessed at
@needs_tesseract
def test_a_page_read_differently_is_refused(ocr_on):
    data = encoded(page())
    with pytest.raises(RedactionError) as error:
        module.render_page(data, ".png", 1, [(7, 30, False)], [(7, 30)], (b"k" * 32, "not-it"))
    assert error.value.code == "source_map_mismatch"


def failing_child(conn, *args):  # module level: the spawned child imports it
    conn.send(("failed", "page_unreadable"))


# web W40: the child reports a failure as a reason, never as an empty page
def test_a_failed_child_is_a_reason(client, monkeypatch):  # noqa: F811
    scan_id = scanned(client, [("letter.pdf", build([text_stream([f"Email: {EMAIL}"])]))])

    monkeypatch.setattr(module, "PAGE_CHILD", failing_child)
    body = page_of(client, scan_id).json()
    assert (body["unavailable_reason"], body["before"], body["detections"]) == (
        "page_unreadable", None, [])
    assert ("original_viewed", "alex") not in events(client, scan_id)


def test_nothing_of_the_page_is_logged(client, caplog):  # noqa: F811
    pdf = build([text_stream([f"Email: {EMAIL}"])])
    scan_id = scanned(client, [("letter.pdf", pdf)])
    caplog.clear()
    page_of(client, scan_id)
    logged = json.dumps([(r.getMessage(), r.__dict__.get("scan_id")) for r in caplog.records])
    assert EMAIL not in logged and "letter" not in logged
