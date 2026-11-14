"""T6 (eng D4, D13, D17, D22, D27): masked previews computed on request,
decisions over HTTP, and Approve and Redact with the "Preview again" check.
Invented values only."""

import hashlib
import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from test_upload_api import KEY, run_worker, upload

import pii_app.api as api
from pii_app import store as store_mod
from pii_app.preview import PAGE_SIZE, preview_mask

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


def test_preview_mask_policy():
    assert preview_mask("Alex Morgan", "PERSON") == "A*** M*****"
    assert preview_mask(EMAIL, "EMAIL") == "a***.m*****@e******.c**"
    assert preview_mask("+91 98765 43210", "PHONE") == "+** ***** *3210"
    assert preview_mask("1234 5678 9012", "IN_AADHAAR") == "**** **** 9012"
    assert preview_mask("12/03/1985", "DATE_OF_BIRTH") == "**/**/****"
    assert preview_mask("hunter2-long-password", "SECRET") == "•" * 8


def test_preview_returns_masks_never_values(client):
    scan_id = scanned(client)
    body = preview(client, scan_id)
    text = json.dumps(body)
    for raw in ("alex.morgan", "Morgan", "98765"):
        assert raw not in text
    rows = {r["entity"]: r for r in body["rows"]}
    assert rows["EMAIL"]["masked"] == "a***.m*****@e******.c**"
    assert rows["EMAIL"]["after"] == "[EMAIL ADDRESS]"
    assert rows["PHONE"]["masked"].endswith("3210")
    assert body["totals"] == {"redact": body["total"], "keep": 0}
    assert {t["entity"] for t in body["types"]} == set(rows)
    assert set(body["hashes"]) == {"occurrences", "config", "style", "sources"}
    assert list(body["removals"].values()) == [[]]  # TXT: nothing else is removed


def test_csv_preview_uses_the_cell(client):
    scan_id = scanned(client, [("people.csv", f"Name,Email\nSam Lee,{EMAIL}\n".encode())])
    rows = preview(client, scan_id)["rows"]
    assert [r["masked"] for r in rows if r["entity"] == "EMAIL"] == ["a***.m*****@e******.c**"]


def test_pages_hold_25_rows_and_read_each_file_once(client, monkeypatch):
    lines = "".join(f"Email: user{i}@example.com\n" for i in range(30)).encode()
    scan_id = scanned(client, [("a.txt", lines), ("b.txt", TXT)])
    storage = api.app.state.uploads.storage
    reads = []
    original = storage.read_all
    monkeypatch.setattr(storage, "read_all", lambda key: reads.append(key) or original(key))
    first = preview(client, scan_id)
    assert (len(first["rows"]), first["page_size"]) == (PAGE_SIZE, 25)
    assert len(reads) == 1  # 25 rows, one file
    reads.clear()
    second = preview(client, scan_id, page=2)
    assert len(second["rows"]) == first["total"] - PAGE_SIZE
    assert len(reads) == 2  # the rest of a.txt and b.txt


def test_formats_without_a_source_map_say_so(client):
    scan_id = scanned(client, [("app.log", TXT)])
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
