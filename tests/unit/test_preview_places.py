"""web W15: Preview samples by page or message: each finding's place, the per-file places
summary, and the file=, place= and first= filters."""

import json

import pytest
from test_preview import NAMED, TXT, client, preview, scanned  # noqa: F401 (fixture)

from pii_app.transform import preview as preview_mod
from pii_app.transform.preview import file_unavailable, place_of

CSV = ("name,email\n" + "".join(f"Person {n},p{n}@example.com\n" for n in range(1, 6))).encode()


# web W15: one rule names a place, for every locus kind the scan writes.
@pytest.mark.parametrize("locus, key, label, where", [
    ("pdf/page/2", "page/2", "Page 2", "Page 2 · page text"),
    ("pdf/page/2/form", "page/2", "Page 2", "Page 2 · form fields"),
    ("image/frame/3", "page/3", "Page 3", "Page 3 · read from the picture"),
    ("csv/row/14", "rows/1", "Rows 1–1,000", "Row 14"),
    ("csv/row/1001", "rows/1001", "Rows 1,001–2,000", "Row 1,001"),
    ("parquet/row/7", "rows/1", "Rows 1–1,000", "Row 7"),
    ("xlsx/sheet/2/row/5", "sheet/2/rows/1", "Sheet 2 · Rows 1–1,000", "Sheet 2 · Row 5"),
    ("xls/sheet/1/row/3", "sheet/1/rows/1", "Sheet 1 · Rows 1–1,000", "Sheet 1 · Row 3"),
    ("eml/headers", "eml/headers", "Email headers", "Email headers"),
    ("eml/body/2", "eml/body/2", "Email body 2", "Email body 2"),
    ("eml/attachment/1/csv/row/2", "eml/attachment/1", "Attachment 1", "Attachment 1 · Row 2"),
    ("msg/headers", "msg/headers", "Email headers", "Email headers"),
    ("zip/3/pdf/page/1", "zip/3/page/1", "Member 3 · Page 1", "Member 3 · Page 1 · page text"),
    ("zip/1/zip/2/text", "zip/1/zip/2/text", "Member 1 · Member 2 · Text",
     "Member 1 · Member 2 · Text"),
    ("pptx/slide/4/para/2", "slide/4", "Slide 4", "Slide 4"),
    ("pptx/slide/4/notes/para/1", "slide/4", "Slide 4", "Slide 4 · notes"),
    ("docx/body/2/row/0/cell/1/0", "docx", "Body", "Body"),
    ("docx/section/0/first_page_header/1", "section/1/first_page_header",
     "Section 1 · first page header", "Section 1 · first page header"),
    ("jsonl/12/name", "lines/1", "Lines 1–1,000", "Line 12"),
    ("cobol/record/3", "records/1", "Records 1–1,000", "Record 3"),
    ("text", "text", "Text", "Text"),
    ("txt/chars", "text", "Text", "Text"),
    ("log", "log", "Log", "Log"),
    ("html/text", "html", "Page text", "Page text"),
    ("rtf/text", "rtf", "Text", "Text"),
    ("somewhere/new", "other", "Other parts", "Other parts"),
])
def test_place_of_names_every_locus_kind(locus, key, label, where):
    place = place_of(locus)
    assert (place.key, place.label, place.where) == (key, label, where)


# web W15: a place is a position, never a name from inside the file.
@pytest.mark.parametrize("locus", ["json/customer/email", "yaml/owner", "xml/people/person[1]/name[1]",
                                   "json/{key}/0"])
def test_a_place_never_holds_a_key_from_inside_the_file(locus):
    place = place_of(locus)
    assert (place.key, place.label, place.where) == (locus.split("/")[0], "Fields", "Fields")


def test_places_list_each_file_in_document_order_with_counts(client):  # noqa: F811
    from test_redact import EML_DOC

    scan_id = scanned(client, [("notes.txt", TXT), ("thread.eml", EML_DOC)])
    body = preview(client, scan_id)
    assert [f["name"] for f in body["places"]] == ["notes.txt", "thread.eml"]
    txt, eml = body["places"]
    assert [p["label"] for p in txt["places"]] == ["Text"]
    labels = [p["label"] for p in eml["places"]]
    assert labels[0] == "Email headers" and labels[-1].startswith("Attachment")
    assert labels == sorted(labels, key=lambda label: ("headers" not in label, "Attachment" in label))
    assert sum(p["count"] for f in body["places"] for p in f["places"]) == body["total"]
    assert all(p["count"] == p["redact"] + p["keep"] for f in body["places"] for p in f["places"])
    assert all(f["unavailable_reason"] is None for f in body["places"])
    assert all(r["place"] and r["where"] and r["place_key"] for r in body["rows"])
    # Positions only: no value and no name from inside the files.
    assert "alex.morgan" not in json.dumps(body["places"]) and "sam.lee" not in json.dumps(body)


def test_file_and_place_filters_narrow_the_rows(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(preview_mod, "PLACE_ROWS", 2)
    scan_id = scanned(client, [("notes.txt", TXT), ("people.csv", CSV)])
    body = preview(client, scan_id)
    csv_file = next(f for f in body["places"] if f["name"] == "people.csv")
    assert [p["label"] for p in csv_file["places"]] == ["Rows 1–2", "Rows 3–4", "Rows 5–6"]

    only_file = preview(client, scan_id, file=csv_file["file_id"])
    assert {r["file_name"] for r in only_file["rows"]} == {"people.csv"}
    assert only_file["rows_total"] == sum(p["count"] for p in csv_file["places"])
    assert only_file["total"] == body["total"]  # the approval's totals never narrow

    second = csv_file["places"][1]
    only_place = preview(client, scan_id, file=csv_file["file_id"], place=second["key"])
    assert {r["place_key"] for r in only_place["rows"]} == {second["key"]}
    assert only_place["rows_total"] == second["count"]
    assert [r["where"] for r in only_place["rows"]] == sorted(
        (r["where"] for r in only_place["rows"]), key=lambda w: int(w.split()[-1]))
    assert only_place["hashes"] == body["hashes"]  # what is approved doesn't depend on the view


def test_first_gives_the_first_findings_of_every_place(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(preview_mod, "PLACE_ROWS", 2)
    scan_id = scanned(client, [("notes.txt", TXT), ("people.csv", CSV)])
    body = preview(client, scan_id, first=1)
    places = [(f["file_id"], p["key"]) for f in body["places"] for p in f["places"]]
    assert [(r["file_id"], r["place_key"]) for r in body["rows"]] == places
    assert body["rows_total"] == len(places)
    two = preview(client, scan_id, first=2)
    assert two["rows_total"] == sum(min(2, p["count"]) for f in two["places"] for p in f["places"])


@pytest.mark.parametrize("params, code", [
    ({"file": "not-a-file"}, "unknown_file"),
    ({"place": "text"}, "place_needs_file"),
    ({"file": "FILE", "place": "page/99"}, "unknown_place"),
    ({"first": 0}, None),
    ({"first": 11}, None),
])
def test_filters_the_scan_does_not_have_are_refused(client, params, code):  # noqa: F811
    scan_id = scanned(client)
    file_id = preview(client, scan_id)["places"][0]["file_id"]
    params = {k: (file_id if v == "FILE" else v) for k, v in params.items()}
    response = client.get(f"/v1/upload-scans/{scan_id}/preview", params=params, headers=NAMED)
    assert response.status_code == 422
    if code:
        assert response.json()["detail"] == code


def test_a_file_of_another_scan_is_unknown(client):  # noqa: F811
    first = scanned(client)
    other = preview(client, scanned(client), )["places"][0]["file_id"]
    response = client.get(f"/v1/upload-scans/{first}/preview", params={"file": other}, headers=NAMED)
    assert response.status_code == 422 and response.json()["detail"] == "unknown_file"


def test_rows_of_a_place_follow_document_order_not_text_order():
    files = {"f": {"id": "f"}}
    resolved = [{"scan_file_id": "f", "locus": locus, "locus_start": start, "decision": "redact"}
                for locus, start in [("pdf/page/10", 0), ("pdf/page/2", 5), ("pdf/page/2", 1)]]
    rows = preview_mod._select(resolved, files, None, None, 5)
    assert [(r["locus"], r["locus_start"]) for r in rows] == [
        ("pdf/page/2", 1), ("pdf/page/2", 5), ("pdf/page/10", 0)]


@pytest.mark.parametrize("extension, size, state, reason", [
    (".txt", 10, "present", None),
    (".pdf", 10, "present", None),
    (".zip", 10, "present", "format_not_previewable"),
    (".csv", preview_mod.LARGE_PREVIEW_BYTES + 1, "present", None),
    (".docx", preview_mod.LARGE_PREVIEW_BYTES + 1, "present", "file_too_large_to_preview"),
    (".txt", 10, "deleted", "files_deleted"),
])
def test_files_that_cannot_be_previewed_are_named_before_reading_them(extension, size, state, reason):
    assert file_unavailable({"files_state": state}, {"extension": extension, "size_bytes": size}) == reason


def test_the_detection_viewer_names_places_with_the_same_words(client):  # noqa: F811
    from test_redact import EML_DOC

    scan_id = scanned(client, [("thread.eml", EML_DOC)])
    body = preview(client, scan_id)
    file_id = body["places"][0]["file_id"]
    doc = client.get(f"/v1/upload-scans/{scan_id}/files/{file_id}/document", headers=NAMED).json()
    assert [s["where"] for s in doc["sections"]] == [place_of(s["locus"]).where for s in doc["sections"]]
    spans = {span["occurrence_id"]: span["where"] for s in doc["sections"] for span in s["spans"]}
    assert all(spans[r["occurrence_id"]] == r["where"] for r in body["rows"] if r["occurrence_id"] in spans)
    assert spans and "sam.lee" not in json.dumps(doc)
