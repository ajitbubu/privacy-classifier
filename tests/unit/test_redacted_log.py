"""The Redacted Log (web W13; PRD R5, R9, X10): one row per redacted value, with its shape,
the masked output where the style allows it, its file and place, style, time and approver.
Never a value. A reviewer's, and each view and download is on the scan's timeline.
Invented values only."""

import csv
import io

from test_preview import EMAIL, NAMED, TXT, client, preview, scanned  # noqa: F401

import pii_app.api.routes as api
from pii_app.transform.redact import DEFAULT_OPTIONS, StyleOptions
from pii_app.transform.redacted_log import drawn_as, masked_output

PHONE = "+91 98765 43210"


def redact(client, scan_id, style="label"):  # noqa: F811
    seen = preview(client, scan_id, style=style)
    approved = client.post(f"/v1/upload-scans/{scan_id}/approve",
                           json={"style": style, "hashes": seen["hashes"], "confirm": True},
                           headers=NAMED)
    assert approved.status_code == 202, approved.text
    api.app.state.uploads.redactions.run_once()


def log(client, scan_id, **params):  # noqa: F811
    response = client.get(f"/v1/upload-scans/{scan_id}/redacted-log", params=params, headers=NAMED)
    assert response.status_code == 200, response.text
    return response


def events(client, scan_id):  # noqa: F811
    return [e["action"] for e in
            client.get(f"/v1/upload-scans/{scan_id}", headers=NAMED).json()["events"]]


# web W13 (PRD R5, X10): a row per redacted value; shape and output, never the value
def test_each_redacted_value_is_a_row_with_its_shape_place_style_and_approver(client):  # noqa: F811
    scan_id = scanned(client)
    redact(client, scan_id)
    response = log(client, scan_id)
    body = response.json()
    rows = {r["entity"]: r for r in body["rows"]}
    assert {"EMAIL", "PHONE"} <= set(rows) and body["total"] == len(body["rows"])
    email = rows["EMAIL"]
    assert email["shape"] == "XXXX.XXXXXX@XXXXXXX.XXX"
    assert email["masked_output"] == "[EMAIL ADDRESS]"
    assert (email["file"], email["style"], email["approved_by"]) == ("notes.txt", "label", "alex")
    assert email["locus"] == "text" and email["redacted_ms"] > 0 and email["drawn"] == "text"
    assert EMAIL not in response.text and PHONE not in response.text and "Alex" not in response.text
    assert body["run"]["approved_by"] == "alex"
    assert events(client, scan_id).count("redacted_log_viewed") == 1
    log(client, scan_id, offset=1)  # the next page of the same view is not a new view
    assert events(client, scan_id).count("redacted_log_viewed") == 1


# web W13 (PRD R9): a count opens the log filtered to exactly those values, page by page
def test_filters_and_pages(client):  # noqa: F811
    scan_id = scanned(client, [("a.txt", TXT), ("b.txt", f"Write to {EMAIL}\n".encode())])
    redact(client, scan_id)
    everything = log(client, scan_id).json()
    emails = log(client, scan_id, entity="EMAIL").json()
    assert emails["total"] == 2 and {r["entity"] for r in emails["rows"]} == {"EMAIL"}
    second = emails["rows"][1]["file_id"]
    in_b = log(client, scan_id, file_id=second).json()
    assert [(r["file"], r["entity"]) for r in in_b["rows"]] == [("b.txt", "EMAIL")]
    assert log(client, scan_id, style="blackout").json()["total"] == 0
    first = log(client, scan_id, limit=1).json()
    rest = log(client, scan_id, offset=1, limit=200).json()
    assert first["total"] == everything["total"] and len(first["rows"]) == 1
    assert [r["id"] for r in first["rows"] + rest["rows"]] == [r["id"] for r in everything["rows"]]
    assert [r["file"] for r in everything["rows"]][0] == "a.txt"  # file order, then place


# web W101 (canvas 06b): search by file or place, any case; a % or _ is a letter, not a wildcard;
# each row says its place in words
def test_search_by_file_or_place(client):  # noqa: F811
    scan_id = scanned(client, [("a.txt", TXT), ("b_1.txt", f"Write to {EMAIL}\n".encode())])
    redact(client, scan_id)
    everything = log(client, scan_id).json()
    in_b = log(client, scan_id, q="B_1").json()
    assert {r["file"] for r in in_b["rows"]} == {"b_1.txt"} and in_b["total"] == 1
    assert log(client, scan_id, q="%").json()["total"] == 0
    assert log(client, scan_id, q="b_").json()["total"] == 1
    assert log(client, scan_id, q="a_").json()["total"] == 0  # "_" is not any letter
    assert log(client, scan_id, q="text").json()["total"] == everything["total"]  # the place
    assert {r["place"] for r in everything["rows"]} == {"Text"}
    exported = client.get(f"/v1/upload-scans/{scan_id}/redacted-log.csv", params={"q": "b_1"}, headers=NAMED)
    assert len(list(csv.reader(io.StringIO(exported.text)))) == 2  # the header and the one row


# web W13: only what was redacted; kept values and values awaiting approval are not rows
def test_kept_and_unapproved_values_are_not_in_the_log(client):  # noqa: F811
    scan_id = scanned(client)
    assert log(client, scan_id).json() == {"rows": [], "total": 0, "offset": 0, "run": None,
                                           "files_state": "present"}
    api.app.state.uploads.store.set_type_decision(scan_id, "PHONE", "keep", None, "Helpline", "alex")
    redact(client, scan_id)
    rows = log(client, scan_id).json()["rows"]
    assert "PHONE" not in {r["entity"] for r in rows} and "EMAIL" in {r["entity"] for r in rows}
    assert "Helpline" not in str(rows)


# web W13: a file whose copy could not be made redacted nothing, so it has no rows
def test_a_file_that_could_not_be_redacted_has_no_rows(client):  # noqa: F811
    scan_id = scanned(client, [("people.yaml", f"email: {EMAIL}\n".encode())])  # no YAML writer
    redact(client, scan_id)
    assert log(client, scan_id).json()["total"] == 0


# web W13 (K18): the log is a named reviewer's
def test_a_viewer_cannot_see_the_log(client, monkeypatch):  # noqa: F811
    scan_id = scanned(client)
    redact(client, scan_id)
    monkeypatch.setattr(api.app.state, "api_roles", {"alex": "viewer"})
    for path in ("redacted-log", "redacted-log.csv"):
        refused = client.get(f"/v1/upload-scans/{scan_id}/{path}", headers=NAMED)
        assert (refused.status_code, refused.json()["detail"]) == (403, "role_required")
    assert "redacted_log_viewed" not in events(client, scan_id)
    assert client.get("/v1/upload-scans/missing/redacted-log", headers=NAMED).status_code == 404


# web W13 (PRD R5): the log as CSV, filtered as on screen; a shape is never a formula
def test_the_log_downloads_as_csv_and_is_recorded(client):  # noqa: F811
    scan_id = scanned(client)
    redact(client, scan_id)
    response = client.get(f"/v1/upload-scans/{scan_id}/redacted-log.csv", params={"entity": "PHONE"},
                          headers=NAMED)
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    [header, *rows] = list(csv.reader(io.StringIO(response.text)))
    assert header == ["data_type", "masked_output", "shape", "file", "location", "style", "drawn",
                      "redacted_ms", "approved_by"]
    assert [r[0] for r in rows] == ["PHONE"]
    assert rows[0][2].startswith("'+")  # +XX XXXXX XXXXX would be a formula
    assert PHONE not in response.text and EMAIL not in response.text
    assert "redacted_log_exported" in events(client, scan_id)


# web W13: after the scan's files are deleted, so are its findings: the log is empty
def test_after_deletion_the_log_is_empty(client):  # noqa: F811
    scan_id = scanned(client)
    redact(client, scan_id)
    deleted = client.delete(f"/v1/upload-scans/{scan_id}/files", headers=NAMED)
    assert deleted.status_code in (200, 202, 204), deleted.text
    body = log(client, scan_id).json()
    assert body["total"] == 0 and body["files_state"] != "present"


# web W13: the output from the shape only where the style says nothing more about the value
def test_masked_output_comes_from_the_shape_only_for_shape_styles():
    shape = "XXX-XX-XXXX"
    assert masked_output(shape, "SSN", "blackout", DEFAULT_OPTIONS, None) == "█" * len(shape)
    assert masked_output(shape, "SSN", "asterisks", DEFAULT_OPTIONS, None) == "*" * len(shape)
    fixed = StyleOptions(asterisk_char="#", asterisk_fixed=True)
    assert masked_output(shape, "SSN", "asterisks", fixed, None) == "#" * 8
    numbered = StyleOptions(label_numbered=True)
    assert masked_output(None, "EMAIL", "label", numbered, 3) == "[EMAIL ADDRESS 3]"
    for style in ("hash", "pseudonymize", "tokenize", "generalize", "partial"):
        assert masked_output(shape, "SSN", style, DEFAULT_OPTIONS, 1) is None
    assert masked_output(None, "SSN", "blackout", DEFAULT_OPTIONS, None) is None  # no shape


# PRD X9, X10: an image or a PDF page draws a black box whatever the style; a PDF's form
# fields are left out of the copy. The row says so and shows no output.
def test_pictures_are_drawn_as_boxes_and_pdf_forms_removed():
    assert drawn_as(".png", "image/text") == "boxes"
    assert drawn_as(".pdf", "pdf/page/1/text") == "boxes"
    assert drawn_as(".pdf", "pdf/page/1/form") == "removed"
    assert drawn_as(".txt", "text") == "text" and drawn_as(".docx", "docx/para/1") == "text"
