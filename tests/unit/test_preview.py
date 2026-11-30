"""ui T6 (ui eng D4, D13, D17, D22, D27): masked previews computed on request,
decisions over HTTP, and Approve and Redact with the "Preview again" check.
Invented values only."""

import hashlib
import json

import pytest
import sqlalchemy as sa
from fastapi import HTTPException
from fastapi.testclient import TestClient
from test_upload_api import KEY, run_worker, upload

import pii_app.api.routes as api
from pii_app.audit.shape import shape
from pii_app.store import store as store_mod
from pii_app.transform.preview import PAGE_SIZE

NAMED = {"X-API-Key": KEY, "X-PII-CSRF": "1"}
EMAIL = "alex.morgan@example.com"
TXT = f"Name: Alex Morgan\nEmail: {EMAIL}\nPhone: +91 98765 43210\n".encode()


@pytest.fixture
def client(monkeypatch, tmp_path):
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    key_file = tmp_path / "storage.key"
    key_file.write_bytes(bytes(range(32)))
    key_file.chmod(0o600)
    keyring = tmp_path / "keyring.json"
    keyring.write_text(json.dumps({"active": "k1", "keys": {"k1": "ab" * 32}}))
    api_keys = tmp_path / "api-keys.json"
    api_keys.write_text(json.dumps({hashlib.sha256(KEY.encode()).hexdigest(): "alex"}))
    for name, value in {"PII_NER_PROVIDER": "none", "PII_STORE_URL": url,
                        "PII_DATA_DIR": str(tmp_path / "data"),
                        "PII_STORAGE_KEY_FILE": str(key_file), "PII_HMAC_KEYRING": str(keyring),
                        "PII_API_KEYS_FILE": str(api_keys), "PII_OCR": "off"}.items():
        monkeypatch.setenv(name, value)
    with TestClient(api.app) as test_client:
        yield test_client


def scanned(client, files=(("notes.txt", TXT),)):
    scan_id = client.post("/v1/upload-scans", json={"name": "Q3"}, headers=NAMED).json()["id"]
    for name, body in files:
        assert upload(client, scan_id, name, body).status_code == 201
    client.post(f"/v1/upload-scans/{scan_id}/start", json={"pack": "GDPR", "style": "label"},
                headers=NAMED)
    run_worker()
    return scan_id


def preview(client, scan_id, **params):
    response = client.get(f"/v1/upload-scans/{scan_id}/preview", params=params, headers=NAMED)
    assert response.status_code == 200, response.text
    return response.json()


# web K1 (superseding ui eng D4's partial reveal): Preview shows the value's shape only.
def test_preview_shows_the_shape_not_a_character_of_the_value():
    assert shape("Alex Morgan", "PERSON") == "XXXX XXXXXX"
    assert shape(EMAIL, "EMAIL") == "XXXX.XXXXXX@XXXXXXX.XXX"
    assert shape("+91 98765 43210", "PHONE") == "+XX XXXXX XXXXX"
    assert shape("1234 5678 9012", "IN_AADHAAR") == "XXXX XXXX XXXX"
    assert shape("12/03/1985", "DATE_OF_BIRTH") == "XX/XX/XXXX"
    assert shape("hunter2-long-password", "SECRET") == "•" * 8


def test_preview_returns_masks_never_values(client):
    scan_id = scanned(client)
    body = preview(client, scan_id)
    text = json.dumps(body)
    for raw in ("alex.morgan", "Morgan", "98765"):
        assert raw not in text
    rows = {r["entity"]: r for r in body["rows"]}
    assert rows["EMAIL"]["masked"] == "XXXX.XXXXXX@XXXXXXX.XXX"
    assert rows["EMAIL"]["after"] == "[EMAIL ADDRESS]"
    assert rows["PHONE"]["masked"] == "+XX XXXXX XXXXX"  # web K1: no digit kept
    assert body["totals"] == {"redact": body["total"], "keep": 0, "keep_needs_review": 0}
    assert {t["entity"] for t in body["types"]} == set(rows)
    assert set(body["hashes"]) == {"occurrences", "config", "style", "sources"}
    assert [r["items"] for r in body["removals"]] == [[]]  # TXT: nothing else is removed


def test_csv_preview_uses_the_cell(client):
    scan_id = scanned(client, [("people.csv", f"Name,Email\nSam Lee,{EMAIL}\n".encode())])
    rows = preview(client, scan_id)["rows"]
    assert [r["masked"] for r in rows if r["entity"] == "EMAIL"] == ["XXXX.XXXXXX@XXXXXXX.XXX"]


def test_pages_hold_25_rows_and_read_each_file_once(client, monkeypatch):
    lines = "".join(f"Email: user{i}@example.com\n" for i in range(30)).encode()
    scan_id = scanned(client, [("a.txt", lines), ("b.txt", TXT)])
    # Each file is read and mapped once, in an isolated child; its map is then
    # cached, so a later page only maps the files it hasn't seen.
    reads = []
    original = preview_mod.run_isolated
    monkeypatch.setattr(preview_mod, "run_isolated",
                        lambda *args, **kwargs: reads.append(args[2][1]) or original(*args, **kwargs))
    monkeypatch.setattr(preview_mod, "_cache", type(preview_mod._cache)())
    first = preview(client, scan_id)
    assert (len(first["rows"]), first["page_size"]) == (PAGE_SIZE, 25)
    assert len(reads) == 1  # 25 rows, one file
    reads.clear()
    second = preview(client, scan_id, page=2)
    assert len(second["rows"]) == first["total"] - PAGE_SIZE
    assert len(reads) == 1  # a.txt is cached; only b.txt is mapped


def test_formats_without_a_source_map_say_so(client):
    scan_id = scanned(client, [("notes.yaml", TXT)])
    row = preview(client, scan_id)["rows"][0]
    assert (row["masked"], row["unavailable_reason"]) == (None, "format_not_previewable")


def test_decisions_over_http(client):
    scan_id = scanned(client)
    base = f"/v1/upload-scans/{scan_id}/decisions"
    missing = client.put(f"{base}/types/EMAIL", json={"decision": "keep"}, headers=NAMED)
    assert (missing.status_code, missing.json()["detail"]) == (422, "keep_reason_required")
    assert client.put(f"{base}/types/NOPE", json={"decision": "redact"},
                      headers=NAMED).status_code == 422
    assert client.put(f"{base}/types/EMAIL", json={"decision": "keep", "reason": "Shared inbox"},
                      headers=NAMED).status_code == 200
    body = preview(client, scan_id)
    email = next(r for r in body["rows"] if r["entity"] == "EMAIL")
    assert (email["decision"], email["provenance"], email["after"]) == (
        "keep", "rule:EMAIL", None)
    assert next(t for t in body["types"] if t["entity"] == "EMAIL")["rule"]["reason"] == (
        "Shared inbox")

    phone = next(r for r in body["rows"] if r["entity"] == "PHONE")
    response = client.put(f"{base}/findings/{phone['occurrence_id']}",
                          json={"decision": "redact", "style": "asterisks"}, headers=NAMED)
    assert response.status_code == 200
    phone = next(r for r in preview(client, scan_id)["rows"] if r["entity"] == "PHONE")
    assert (phone["style"], phone["after"]) == ("asterisks", "*" * 15)

    other = scanned(client)
    assert client.put(f"/v1/upload-scans/{other}/decisions/findings/{phone['occurrence_id']}",
                      json={"decision": None}, headers=NAMED).status_code == 404


def test_audited_actions_need_a_named_person():
    with pytest.raises(HTTPException) as error:
        api.named_actor(api.SHARED_KEY_ACTOR)
    assert error.value.detail == "named_actor_required"
    assert api.named_actor("alex") == "alex"


def test_approve_runs_the_previewed_snapshot_or_asks_to_preview_again(client):
    scan_id = scanned(client)
    url = f"/v1/upload-scans/{scan_id}/approve"
    seen = preview(client, scan_id)
    assert client.post(url, json={"style": "label", "hashes": seen["hashes"], "confirm": False},
                       headers=NAMED).status_code == 422

    client.put(f"/v1/upload-scans/{scan_id}/decisions/types/PHONE",
               json={"decision": "keep", "reason": "Helpline"}, headers=NAMED)
    stale = client.post(url, json={"style": "label", "hashes": seen["hashes"], "confirm": True},
                        headers=NAMED)
    assert stale.status_code == 409
    assert stale.json()["detail"] == {"code": "approval_stale", "changed": ["style"]}

    seen = preview(client, scan_id)
    approved = client.post(url, json={"style": "label", "hashes": seen["hashes"],
                                      "confirm": True}, headers=NAMED)
    assert approved.status_code == 202
    api.app.state.uploads.redactions.run_once()
    latest = client.get(f"/v1/upload-scans/{scan_id}/redactions", headers=NAMED).json()
    assert latest["approved_by"] == "alex"
    file_id = latest["files"][0]["scan_file_id"]
    body = client.get(f"/v1/upload-scans/{scan_id}/redactions/files/{file_id}",
                      headers=NAMED).content.decode()
    assert EMAIL not in body and "+91 98765 43210" in body  # the kept phone stays


def test_json_file_previews_redacts_and_downloads(client):
    doc = json.dumps({"customer": {"name": "Sam Lee", "email": EMAIL}}, indent=2).encode()
    scan_id = scanned(client, [("crm.json", doc)])
    rows = preview(client, scan_id)["rows"]
    assert [r["masked"] for r in rows if r["entity"] == "EMAIL"] == ["XXXX.XXXXXX@XXXXXXX.XXX"]
    seen = preview(client, scan_id)
    client.post(f"/v1/upload-scans/{scan_id}/approve",
                json={"style": "label", "hashes": seen["hashes"], "confirm": True}, headers=NAMED)
    api.app.state.uploads.redactions.run_once()
    file_id = client.get(f"/v1/upload-scans/{scan_id}/redactions", headers=NAMED).json()["files"][0]
    assert file_id["status"] == "verified"
    body = client.get(f"/v1/upload-scans/{scan_id}/redactions/files/{file_id['scan_file_id']}",
                      headers=NAMED).content
    assert json.loads(body) == {"customer": {"name": "Sam Lee", "email": "[EMAIL ADDRESS]"}}


def test_xml_removals_are_listed_before_approval_and_snapshotted(client):
    doc = (b'<?xml version="1.0"?>\n<!-- internal note -->\n'
           b'<people><email>alex.morgan@example.com</email></people>\n')
    scan_id = scanned(client, [("people.xml", doc)])
    seen = preview(client, scan_id)
    assert [(r["name"], r["items"]) for r in seen["removals"]] == [("people.xml", ["1 comment"])]
    client.post(f"/v1/upload-scans/{scan_id}/approve",
                json={"style": "label", "hashes": seen["hashes"], "confirm": True}, headers=NAMED)
    with api.app.state.uploads.store.engine.connect() as conn:
        inventory = conn.execute(sa.select(store_mod.approvals.c.removal_inventory)).scalar()
    assert list(inventory.values()) == [["1 comment"]]
    api.app.state.uploads.redactions.run_once()
    latest = client.get(f"/v1/upload-scans/{scan_id}/redactions", headers=NAMED).json()
    body = client.get(f"/v1/upload-scans/{scan_id}/redactions/files/{latest['files'][0]['scan_file_id']}",
                      headers=NAMED).content.decode()
    assert "internal note" not in body and "[EMAIL ADDRESS]" in body


def test_email_previews_headers_bodies_and_attachments(client):
    from test_redact import EML_DOC

    scan_id = scanned(client, [("thread.eml", EML_DOC)])
    body = preview(client, scan_id)
    loci = {r["occurrence_id"]: r for r in body["rows"]}
    assert all(r["masked"] is not None for r in loci.values()), [r for r in loci.values() if not r["masked"]]
    assert "sam.lee" not in json.dumps(body) and "alex.morgan" not in json.dumps(body)
    [removals] = body["removals"]
    assert "1 attachment that can't be redacted yet (PDF)" in removals["items"]


def test_excel_previews_redacts_and_lists_removals(client):
    import io
    import zipfile

    from test_redact import XLSX_DOC

    scan_id = scanned(client, [("payroll.xlsx", XLSX_DOC)])
    seen = preview(client, scan_id)
    assert all(r["masked"] for r in seen["rows"])
    assert "1 hidden sheet" in seen["removals"][0]["items"]
    client.post(f"/v1/upload-scans/{scan_id}/approve",
                json={"style": "label", "hashes": seen["hashes"], "confirm": True}, headers=NAMED)
    api.app.state.uploads.redactions.run_once()
    latest = client.get(f"/v1/upload-scans/{scan_id}/redactions", headers=NAMED).json()
    assert latest["files"][0]["status"] == "verified"
    body = client.get(f"/v1/upload-scans/{scan_id}/redactions/files/{latest['files'][0]['scan_file_id']}",
                      headers=NAMED).content
    parts = zipfile.ZipFile(io.BytesIO(body))
    text = "".join(parts.read(name).decode("utf-8", "replace") for name in parts.namelist())
    assert "[EMAIL ADDRESS]" in text  # the masks are really in the workbook
    for raw in (EMAIL, "hidden.person", "boss@example.com", "Asha Rao", "Payroll Alex"):
        assert raw not in text


def test_word_previews_redacts_and_lists_removals(client):
    from test_redact import DOCX_DOC, DOCX_RAW, _docx_text

    scan_id = scanned(client, [("letter.docx", DOCX_DOC)])
    seen = preview(client, scan_id)
    assert all(r["masked"] for r in seen["rows"])
    assert "1 tracked change" in seen["removals"][0]["items"]
    client.post(f"/v1/upload-scans/{scan_id}/approve",
                json={"style": "label", "hashes": seen["hashes"], "confirm": True}, headers=NAMED)
    api.app.state.uploads.redactions.run_once()
    latest = client.get(f"/v1/upload-scans/{scan_id}/redactions", headers=NAMED).json()
    assert latest["files"][0]["status"] == "verified"
    body = client.get(f"/v1/upload-scans/{scan_id}/redactions/files/{latest['files'][0]['scan_file_id']}",
                      headers=NAMED).content
    text = _docx_text(body)
    assert "[EMAIL ADDRESS]" in text and [raw for raw in DOCX_RAW if raw in text] == []


# --- large files through the offsets index (Wave 3, ui T11 step 4c) ------------------------

import io  # noqa: E402
import random  # noqa: E402

from pii_app.transform import preview as preview_mod  # noqa: E402


def _all_rows(client, scan_id):
    first = preview(client, scan_id)
    pages = -(-first["total"] // PAGE_SIZE)
    return [row for page in range(1, pages + 1)
            for row in preview(client, scan_id, page=page)["rows"]]


def _visible(rows):
    return [(r["entity"], r["masked"], r["after"], r["unavailable_reason"]) for r in rows]


@pytest.mark.parametrize("name, body", [
    ("notes.txt", ("\ufeff" + "Ünïcode — " + TXT.decode() * 40).encode()),
    ("app.log", ("2026-01-01 INFO contact " + EMAIL + " ok\n").encode() * 60),
    ("people.csv", ("Name,Email,Phone\r\n" + "".join(
        f'Person {i},user{i}@example.com,"+91 98765 4321{i % 10}"\r\n'
        for i in range(60))).encode()),
])
def test_large_file_preview_matches_the_whole_file_map(client, monkeypatch, name, body):
    scan_id = scanned(client, [(name, body)])
    small = _all_rows(client, scan_id)
    assert small and all(r["masked"] for r in small)
    monkeypatch.setattr(preview_mod, "LARGE_PREVIEW_BYTES", 10)  # every file is "large"
    monkeypatch.setattr(preview_mod, "INDEX_EVERY_CHARS", 50)
    monkeypatch.setattr(preview_mod, "INDEX_EVERY_ROWS", 7)
    preview_mod._cache.clear()
    assert _visible(_all_rows(client, scan_id)) == _visible(small)
    assert len(preview_mod._cache) == 1  # built once, reused for every page


def test_large_files_of_other_types_say_why_there_is_no_preview(client, monkeypatch):
    scan_id = scanned(client, [("crm.json", f'{{"email": "{EMAIL}"}}'.encode())])
    monkeypatch.setattr(preview_mod, "LARGE_PREVIEW_BYTES", 10)
    rows = preview(client, scan_id)["rows"]
    assert rows and {r["unavailable_reason"] for r in rows} == {"file_too_large_to_preview"}
    assert all(r["masked"] is None for r in rows)


@pytest.mark.parametrize("seed", range(15))
def test_text_index_reads_any_range_across_checkpoints(monkeypatch, seed):
    rng = random.Random(seed)
    text = "".join(rng.choice(["a", "é", "😀", "\n", "\ufeff", "—"])
                   for _ in range(rng.randrange(1, 600)))
    data = (("\ufeff" if seed % 2 else "") + text).encode()
    text = data.decode("utf-8-sig")  # the scan's coordinates: a leading BOM isn't counted
    monkeypatch.setattr(preview_mod, "INDEX_EVERY_CHARS", rng.randrange(1, 40))
    reader = io.BytesIO(data)
    index = preview_mod.text_index(reader)
    for _ in range(30 if text else 0):
        start = rng.randrange(0, len(text))
        end = rng.randrange(start + 1, len(text) + 1)
        assert preview_mod.text_value(reader, index, start, end) == text[start:end]
    assert preview_mod.text_value(reader, index, 0, len(text) + 1) is None


@pytest.mark.parametrize("seed", range(15))
def test_csv_index_finds_every_row(monkeypatch, seed):
    import csv as csv_mod

    from pii_app.extract.core import csv_dialect, table_segments

    rng = random.Random(seed)
    rows = [[""]] * rng.randrange(0, 3) + [["Name", "Note"]] + [
        [rng.choice(["Sam", "é😀", 'a "q"', "x,y"]), rng.choice(["", "multi\nline", " k"])]
        for _ in range(rng.randrange(1, 40))]
    buffer = io.StringIO(newline="")
    csv_mod.writer(buffer, lineterminator=rng.choice(["\r\n", "\n"])).writerows(rows)
    text = buffer.getvalue()
    monkeypatch.setattr(preview_mod, "INDEX_EVERY_ROWS", rng.randrange(1, 6))
    reader = io.BytesIO((("\ufeff" if seed % 2 else "") + text).encode())
    index = preview_mod.csv_index(reader)
    parsed = csv_mod.reader(io.StringIO(text, newline=""), csv_dialect(text))
    expected = {spec["path"]: spec["text"] for spec in table_segments(parsed, "csv")}
    for number in range(1, len(rows) + 2):
        assert preview_mod.csv_row_text(reader, index, number) == expected.get(f"csv/row/{number}")



# Regression: Preview called partly_redacted once per file over the whole list.
# Found by /review on 2026-11-14 (PR #1).
def test_preview_computes_partly_redacted_once(client, monkeypatch):
    from pii_app.transform import preview as preview_mod

    scan_id = scanned(client, files=(("a.txt", TXT), ("b.txt", TXT), ("c.txt", TXT)))
    calls = []
    real = preview_mod.partly_redacted
    monkeypatch.setattr(preview_mod, "partly_redacted",
                        lambda items: calls.append(len(items)) or real(items))
    preview(client, scan_id)
    assert len(calls) == 1  # once over the scan, not once per file


def crashing_preview_child(conn, *_args):
    import os

    os._exit(3)  # a parser bug or a bomb: the process dies


# Regression: Preview parsed untrusted XLSX/DOCX/EML/JSON (and indexed large files)
# inside the API process with no time or memory limit; a crafted file could take
# the API down, and any parser exception was a 500 for the whole page. Parsing now
# runs in an isolated child. Found by /review on 2026-11-14 (PR #1).
def test_preview_parses_files_outside_the_api_process(client, monkeypatch):
    from pii_app.transform import preview as preview_mod

    scan_id = scanned(client)

    def never_in_the_api_process(*_args, **_kwargs):
        raise AssertionError("parsed in the API process")

    monkeypatch.setattr(preview_mod, "source_texts", never_in_the_api_process)
    monkeypatch.setattr(preview_mod, "_cache", type(preview_mod._cache)())
    rows = {r["entity"]: r for r in preview(client, scan_id)["rows"]}
    assert rows["EMAIL"]["masked"] == "XXXX.XXXXXX@XXXXXXX.XXX"  # the child read it


def test_a_preview_child_that_dies_marks_the_file_unavailable(client, monkeypatch):
    from pii_app.transform import preview as preview_mod

    scan_id = scanned(client)
    monkeypatch.setattr(preview_mod, "PREVIEW_CHILD", crashing_preview_child)
    monkeypatch.setattr(preview_mod, "_cache", type(preview_mod._cache)())
    body = preview(client, scan_id)  # the page still loads
    assert body["rows"] and all(r["masked"] is None for r in body["rows"])
    assert {r["unavailable_reason"] for r in body["rows"]} == {"source_unavailable"}


def test_clearing_a_type_rule_over_http_records_the_person(client):
    import sqlalchemy as sa

    scan_id = scanned(client)
    base = f"/v1/upload-scans/{scan_id}/decisions/types/EMAIL"
    assert client.put(base, json={"decision": "redact"}, headers=NAMED).status_code == 200
    assert client.delete(base, headers=NAMED).status_code == 200
    store = api.app.state.uploads.store
    with store.engine.connect() as conn:
        rows = conn.execute(sa.select(store_mod.decision_events.c.action,
                                      store_mod.decision_events.c.actor)
                            .order_by(store_mod.decision_events.c.id)).all()
    assert [tuple(r) for r in rows] == [("set", "alex"), ("cleared", "alex")]


# --- style options (PRD X3, X5, X7; TODOS.md open product question) -------------------


def start_with(client, body, files=(("notes.txt", TXT),)):
    scan_id = client.post("/v1/upload-scans", json={"name": "Q3"}, headers=NAMED).json()["id"]
    for name, data in files:
        assert upload(client, scan_id, name, data).status_code == 201
    response = client.post(f"/v1/upload-scans/{scan_id}/start", json=body, headers=NAMED)
    return scan_id, response


def redacted_text(client, scan_id, style):
    seen = preview(client, scan_id, style=style)
    approved = client.post(f"/v1/upload-scans/{scan_id}/approve",
                           json={"style": style, "hashes": seen["hashes"], "confirm": True},
                           headers=NAMED)
    assert approved.status_code == 202
    api.app.state.uploads.redactions.run_once()
    [file] = client.get(f"/v1/upload-scans/{scan_id}/redactions", headers=NAMED).json()["files"]
    assert file["status"] == "verified"
    return seen, client.get(f"/v1/upload-scans/{scan_id}/redactions/files/{file['scan_file_id']}",
                            headers=NAMED).content.decode()


def test_style_options_reach_the_preview_and_the_redacted_copy(client):
    options = {"asterisk_char": "#", "asterisk_fixed": True}
    scan_id, started = start_with(client, {"pack": "GDPR", "style": "asterisks",
                                          "style_options": options})
    assert started.status_code == 200
    assert started.json()["config"]["style_options"] == {
        "asterisk_char": "#", "asterisk_fixed": True, "label_brackets": "square",
        "label_case": "upper", "partial_keep": 4, "partial_side": "end", "label_text": {},
        "label_numbered": False, "partial_names": False}  # gap T75: stored with its default
    run_worker()

    seen, body = redacted_text(client, scan_id, "asterisks")
    assert {row["after"] for row in seen["rows"]} == {"########"}  # web K17: 8  # what the reviewer approves
    # is what is written (rules-only mode does not detect the name)
    assert body == "Name: Alex Morgan\nEmail: ########\nPhone: ########\n"
    with api.app.state.uploads.store.engine.connect() as conn:  # and kept with the approval
        [stored] = conn.execute(sa.text("SELECT style_options FROM approvals")).scalars().all()
    assert json.loads(stored)["asterisk_char"] == "#"


def test_label_and_partial_options_in_the_redacted_copy(client):
    scan_id, _ = start_with(client, {"pack": "GDPR", "style": "label", "style_options": {
        "label_brackets": "curly", "label_case": "title", "partial_keep": 2, "partial_side": "start"}})
    run_worker()
    client.put(f"/v1/upload-scans/{scan_id}/decisions/types/PHONE",
               json={"decision": "redact", "style": "partial"}, headers=NAMED)
    _seen, body = redacted_text(client, scan_id, "label")
    # Partial keeps the first 2 letters/digits ("91"); the "+" and spaces keep the shape.
    assert body == "Name: Alex Morgan\nEmail: {{Email Address}}\nPhone: +91 ***** *****\n"


def test_label_text_reaches_the_preview_and_the_redacted_copy(client):
    """PRD X4: the label written for a data type can be set, e.g. [WORK EMAIL]."""
    scan_id, started = start_with(client, {"pack": "GDPR", "style": "label", "style_options": {
        "label_text": {"EMAIL": "WORK EMAIL", "PHONE": "TEL"}}})
    assert started.status_code == 200
    run_worker()
    seen, body = redacted_text(client, scan_id, "label")
    assert {row["after"] for row in seen["rows"]} == {"[WORK EMAIL]", "[TEL]"}
    assert body == "Name: Alex Morgan\nEmail: [WORK EMAIL]\nPhone: [TEL]\n"


def test_numbered_labels_give_one_value_one_number_across_the_scan(client):
    """PRD X6: the same value gets the same number everywhere in the scan."""
    first = b"From: alex.morgan@example.com\nCc: sam.lee@example.org\nBcc: Alex.Morgan@Example.com\n"
    second = b"Reply to sam.lee@example.org or kim.rao@example.net. Call +91 98765 43210.\n"
    scan_id, started = start_with(
        client, {"pack": "GDPR", "style": "label", "style_options": {"label_numbered": True}},
        files=(("a.txt", first), ("b.txt", second)))
    assert started.status_code == 200
    run_worker()

    seen = preview(client, scan_id, style="label")
    afters = [row["after"] for row in seen["rows"]]
    assert afters.count("[EMAIL ADDRESS 1]") == 2  # alex, in two spellings
    assert afters.count("[EMAIL ADDRESS 2]") == 2  # sam, in both files
    assert afters.count("[EMAIL ADDRESS 3]") == 1 and afters.count("[PHONE NUMBER 1]") == 1

    client.post(f"/v1/upload-scans/{scan_id}/approve",
                json={"style": "label", "hashes": seen["hashes"], "confirm": True}, headers=NAMED)
    api.app.state.uploads.redactions.run_once()
    files = client.get(f"/v1/upload-scans/{scan_id}/redactions", headers=NAMED).json()["files"]
    assert [f["status"] for f in files] == ["verified", "verified"]
    texts = [client.get(f"/v1/upload-scans/{scan_id}/redactions/files/{f['scan_file_id']}",
                        headers=NAMED).content.decode() for f in files]
    assert texts == [
        "From: [EMAIL ADDRESS 1]\nCc: [EMAIL ADDRESS 2]\nBcc: [EMAIL ADDRESS 1]\n",
        "Reply to [EMAIL ADDRESS 2] or [EMAIL ADDRESS 3]. Call [PHONE NUMBER 1].\n"]


def test_labels_are_not_numbered_unless_asked(client):
    scan_id, _ = start_with(client, {"pack": "GDPR", "style": "label"})
    run_worker()
    _seen, body = redacted_text(client, scan_id, "label")
    assert body == "Name: Alex Morgan\nEmail: [EMAIL ADDRESS]\nPhone: [PHONE NUMBER]\n"


def test_scans_without_options_use_the_defaults(client):
    scan_id, started = start_with(client, {"pack": "GDPR", "style": "label"})
    assert started.json()["config"]["style_options"]["asterisk_char"] == "*"
    run_worker()
    _seen, body = redacted_text(client, scan_id, "label")
    assert "[EMAIL ADDRESS]" in body


@pytest.mark.parametrize("options", [
    {"asterisk_char": "?"}, {"label_brackets": "round"}, {"partial_keep": 0},
    {"partial_keep": 9}, {"partial_side": "middle"}, {"number_each_value": True},
    {"label_text": {"EMAIL": "<b>"}}, {"label_text": {"NOT_A_TYPE": "X"}},
    {"label_text": {"EMAIL": ""}},
])
def test_unknown_style_options_are_refused_at_start(client, options):
    scan_id, started = start_with(client, {"pack": "GDPR", "style": "label",
                                          "style_options": options})
    assert started.status_code == 422
    assert client.get(f"/v1/upload-scans/{scan_id}", headers=NAMED).json()["state"] == "draft"


# web W36: Preview reads a PDF too (it said "isn't available for this file type"), and says
# how the copy writes each value: a black box on a page, nothing for a form field
def test_a_pdf_previews_black_boxes_and_left_out_form_fields(client):
    from test_pdf_form_values import ANNOTS, PHONE, WIDGETS
    from test_redact_pdf import build, text_stream

    data = build([text_stream([f"Contact: {EMAIL}"])], extra=WIDGETS, page_dict=ANNOTS)
    scan_id = scanned(client, files=(("form.pdf", data),))
    rows = preview(client, scan_id)["rows"]
    page = next(r for r in rows if r["entity"] == "EMAIL" and r["output"] == "boxes")
    assert page["masked"] == shape(EMAIL, "EMAIL") and page["unavailable_reason"] is None
    assert set(page["after"]) == {"█"}  # a black box, not the style's label
    form = next(r for r in rows if r["entity"] == "PHONE")
    assert (form["output"], form["after"], form["masked"]) == ("removed", None, shape(PHONE, "PHONE"))


# gap T73: a Broad scan also reports, for review, a checksum-valid number with no label near it
def test_a_broad_scan_reports_an_unlabelled_number_and_a_balanced_one_does_not(client):
    from test_india_ids import valid_aadhaar

    text = f"ref {valid_aadhaar()} shipped\n".encode()
    found = {}
    for mode in ("balanced", "broad"):
        scan_id, started = start_with(client, {"pack": "EVERYTHING", "mode": mode}, files=(("refs.txt", text),))
        assert started.status_code == 200, started.text
        assert started.json()["config"]["mode"] == mode
        run_worker()
        results = client.get(f"/v1/upload-scans/{scan_id}/results", headers=NAMED).json()
        found[mode] = {t["entity"] for t in results["by_type"] if t["detected"] > 0}
    assert "IN_AADHAAR" not in found["balanced"]
    assert "IN_AADHAAR" in found["broad"]
