"""web W55 (redesign E2, redesign O1, E-O6, E-O7): a redacted copy's verification receipt. Counts, data
types, places and codes, never a value; the same after the scan's files are deleted; one wording
per real status; a reviewer's, and each opening recorded. Invented values only."""

import io
import json

from pypdf import PdfReader
from test_preview import EMAIL, NAMED, client, scanned  # noqa: F401
from test_redacted_log import redact  # noqa: F401

import pii_app.api.routes as api
from pii_app.transform.receipt import build_receipt, receipt_pdf

VALUES = (EMAIL, "Alex Morgan", "98765 43210", "98765")


def file_id(client, scan_id):  # noqa: F811
    return api.app.state.uploads.store.list_scan_files(scan_id)[0]["id"]


def receipt(client, scan_id, **params):  # noqa: F811
    base = f"/v1/upload-scans/{scan_id}/redactions/files/{file_id(client, scan_id)}/receipt"
    return client.get(base, params=params, headers=NAMED)


def pdf_text(content: bytes) -> str:
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(content)).pages)


def test_a_verified_copy_has_its_written_counts_and_never_a_value(client):  # noqa: F811
    scan_id = scanned(client)
    redact(client, scan_id)
    body = receipt(client, scan_id)
    assert body.status_code == 200, body.text
    data = body.json()
    assert data["status"] == "verified"
    assert data["statement"] == "The re-scan of the copy found no approved value left and no new detection."
    assert data["counts_kind"] == "written"
    assert {c["entity"]: c["count"] for c in data["counts"]}["EMAIL"] == 1
    assert data["run"]["approved_by"] == "alex"
    assert data["versions"]["verification"]["extraction_version"] >= 3  # set when the run was claimed
    assert data["versions"]["detection"]["policy_version"]
    assert data["leftovers"] == []
    text = json.dumps(data)
    assert not any(value in text for value in VALUES)
    pdf = client.get(f"/v1/upload-scans/{scan_id}/redactions/files/{file_id(client, scan_id)}/receipt.pdf",
                     headers=NAMED)
    assert pdf.headers["content-type"] == "application/pdf"
    words = pdf_text(pdf.content)
    assert "Verification Receipt" in words and "Written, by data type" in words
    assert not any(value in words for value in VALUES)


def test_the_receipt_is_the_same_after_the_files_are_deleted(client):  # noqa: F811
    scan_id = scanned(client)
    redact(client, scan_id)
    before = receipt(client, scan_id).json()
    assert client.delete(f"/v1/upload-scans/{scan_id}/files", headers=NAMED).status_code == 200
    after = receipt(client, scan_id).json()
    assert after["counts"] == before["counts"] and after["counts_kind"] == "written"
    assert after["files_deleted"] is True
    assert after["file"]["name"].startswith("File ")


def test_a_refused_copy_says_why_and_counts_what_was_approved(client):  # noqa: F811
    scan_id = scanned(client, [("people.yaml", f"email: {EMAIL}\n".encode())])  # no YAML writer
    redact(client, scan_id)
    data = receipt(client, scan_id).json()
    assert data["status"] == "not_redacted"
    assert data["reason_code"] == "format_not_supported"
    assert data["statement"] == "Not written: Redaction for this file type isn't available yet."
    assert data["counts_kind"] == "approved"


def test_each_opening_is_recorded_and_a_viewer_is_refused(client, monkeypatch):  # noqa: F811
    scan_id = scanned(client)
    redact(client, scan_id)
    receipt(client, scan_id)
    events = [e["action"] for e in client.get(f"/v1/upload-scans/{scan_id}", headers=NAMED).json()["events"]]
    assert events.count("receipt_viewed") == 1
    monkeypatch.setattr(api.app.state, "api_roles", {"alex": "viewer"})
    refused = receipt(client, scan_id)
    assert (refused.status_code, refused.json()["detail"]) == (403, "role_required")


def test_no_receipt_before_a_run_or_for_another_file(client):  # noqa: F811
    scan_id = scanned(client)
    missing = receipt(client, scan_id)
    assert (missing.status_code, missing.json()["detail"]) == (404, "receipt_not_found")
    redact(client, scan_id)
    other = client.get(f"/v1/upload-scans/{scan_id}/redactions/files/nope/receipt", headers=NAMED)
    assert other.status_code == 404
    assert receipt(client, scan_id, run_id="no-such-run").status_code == 404


def _row(status, *, counts=None, residuals=None, reason=None):
    return {"scan_name": "Q3", "files_deleted": False, "detection_versions": None,
            "run": {"id": "r1", "state": "completed", "approved_by": "alex", "approved_ms": 1,
                    "started_ms": 2, "finished_ms": 3, "versions": None},
            "file": {"scan_file_id": "f1", "display_name": "notes.txt", "ordinal": 0, "status": status,
                     "reason_code": reason, "residuals": residuals, "counts": counts, "finished_ms": 3}}


def test_leftovers_are_listed_by_kind_type_place_and_count_including_the_unlisted():
    data = build_receipt(_row("not_redacted", counts={"EMAIL": 2}, residuals=[
        {"code": "approved_value_left", "entity": "EMAIL", "locus": "line 2", "count": 1},
        {"code": "residuals_not_listed", "entity": None, "locus": None, "count": 7}]))
    assert data["statement"] == "Not written: the re-scan found values left."
    assert data["counts_kind"] == "approved"
    assert [(r["label"], r["name"], r["place"], r["count"]) for r in data["leftovers"]] == [
        ("A value approved for redaction was still in the copy", "Email address", "line 2", 1),
        ("More places, not listed", None, None, 7)]
    assert "more places" in pdf_text(receipt_pdf(data, 1))


def test_failed_in_progress_and_older_copies_are_worded_honestly():
    failed = build_receipt(_row("failed", counts={"EMAIL": 1}, reason="verification_failed"))
    assert (failed["statement"], failed["reason"]) == ("Nothing was written.", "The copy could not be verified")
    assert failed["counts_kind"] == "approved"
    for status in ("queued", "running"):
        assert build_receipt(_row(status))["statement"] == "In progress."
    older = build_receipt(_row("verified"))  # recorded before migration 0032
    assert (older["counts"], older["counts_kind"]) == (None, None)
    assert "Counts not recorded" in pdf_text(receipt_pdf(older, 1))
    assert "clean" not in json.dumps(build_receipt(_row("verified", counts={})))
