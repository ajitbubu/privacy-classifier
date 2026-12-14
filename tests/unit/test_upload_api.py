"""Upload-scan HTTP API (ui T3 api part, ui ET3 downloads): create, upload a raw body
into encrypted storage, start, control, status, and download the latest
redaction run. Invented values only."""

import csv
import io
import json
import os
import zipfile
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from test_worker import make_worker

import pii_app.api.routes as api
from pii_app.extract.core import MAX_BYTES, STREAM_MAX_BYTES
from pii_app.store import store as store_mod

KEY = "k" * 40
AUTH = {"X-API-Key": KEY, "X-PII-CSRF": "1"}
CONTENT = b"Contact alex.morgan@example.com for the invoice.\n"


@pytest.fixture
def client(monkeypatch, tmp_path):
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    key_file = tmp_path / "storage.key"
    key_file.write_bytes(bytes(range(32)))
    key_file.chmod(0o600)
    keyring = tmp_path / "keyring.json"
    keyring.write_text(json.dumps({"active": "k1", "keys": {"k1": "ab" * 32}}))
    for name, value in {"PII_NER_PROVIDER": "none", "PII_API_KEY": KEY,
                        "PII_STORE_URL": url, "PII_DATA_DIR": str(tmp_path / "data"),
                        "PII_STORAGE_KEY_FILE": str(key_file),
                        "PII_HMAC_KEYRING": str(keyring), "PII_OCR": "off"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("PII_API_KEYS_FILE", raising=False)
    with TestClient(api.app) as test_client:
        yield test_client


def upload(client, scan_id, name="notes.txt", body=CONTENT, **headers):
    return client.put(f"/v1/upload-scans/{scan_id}/files", content=body,
                      headers={**AUTH, "X-File-Name": name, **headers})


def new_scan(client, files=(("notes.txt", CONTENT),)):
    scan = client.post("/v1/upload-scans", json={"name": "Q3 records"}, headers=AUTH).json()
    for name, body in files:
        assert upload(client, scan["id"], name, body).status_code == 201
    return scan["id"]


def run_worker():
    up = api.app.state.uploads
    make_worker(up.store, up.storage).run_once()


def test_routes_need_a_key_and_configuration(client, monkeypatch):
    assert client.get("/v1/upload-scans").status_code == 401
    monkeypatch.setattr(api.app.state, "uploads", None)
    response = client.get("/v1/upload-scans", headers=AUTH)
    assert (response.status_code, response.json()["detail"]) == (
        503, "upload_scans_not_configured")


def test_upload_is_encrypted_and_the_name_is_masked(client):
    scan_id = client.post("/v1/upload-scans", json={"name": "Q3"}, headers=AUTH).json()["id"]
    response = upload(client, scan_id, name="alex.morgan%40example.com.txt")
    assert response.status_code == 201
    file = response.json()
    assert "alex.morgan" not in file["name"] and file["name"].endswith(".txt")
    assert set(file) >= {"id", "name", "size_bytes", "stage"}
    assert "storage_key" not in file and "content_sha256" not in file
    # Nothing on disk holds the plaintext: no temp file, no plain object.
    data_dir = Path(os.environ["PII_DATA_DIR"])
    for path in data_dir.rglob("*"):
        if path.is_file():
            assert b"alex.morgan" not in path.read_bytes()
            assert not path.name.endswith(".part")


# PRD U3
def test_upload_admission_rules(client):
    scan_id = client.post("/v1/upload-scans", json={"name": "Q3"}, headers=AUTH).json()["id"]
    cases = [
        (upload(client, scan_id, name="../evil.txt"), 422, "invalid_filename"),
        (upload(client, scan_id, name="tool.exe"), 422, "unsupported_file_type"),
        (upload(client, scan_id, body=b""), 422, "empty_file"),
        # Types read whole keep the 10 MB limit; types read in batches take 2 GB.
        (upload(client, scan_id, name="people.xml", **{"Content-Length": str(MAX_BYTES + 1)}),
         413, "file_size_limit"),
        (upload(client, scan_id, **{"Content-Length": str(STREAM_MAX_BYTES + 1)}), 413,
         "file_size_limit"),
        (upload(client, "00000000-0000-0000-0000-000000000000"), 404, "scan_not_found"),
    ]
    for response, status, code in cases:
        assert (response.status_code, response.json()["detail"]) == (status, code)

    assert client.post(f"/v1/upload-scans/{scan_id}/start", json={"pack": "GDPR"},
                       headers=AUTH).status_code == 409  # no files yet: scan_has_no_files
    assert upload(client, scan_id).status_code == 201
    client.post(f"/v1/upload-scans/{scan_id}/start", json={"pack": "GDPR"}, headers=AUTH)
    late = upload(client, scan_id)
    assert (late.status_code, late.json()["detail"]) == (409, "scan_not_draft")


# PRD S1, C9
def test_start_validates_the_configuration(client):
    scan_id = new_scan(client)
    for body, code in (({"pack": "NOPE"}, "unknown_pack"),
                       ({"pack": "GDPR", "data_types": ["NOPE"]}, "unknown_data_type"),
                       ({"pack": "GDPR", "data_types": []}, "unknown_data_type"),
                       ({"pack": "GDPR", "style": "sparkle"}, "unknown_style")):
        response = client.post(f"/v1/upload-scans/{scan_id}/start", json=body, headers=AUTH)
        assert (response.status_code, response.json()["detail"]) == (422, code)
    response = client.post(f"/v1/upload-scans/{scan_id}/start",
                           json={"pack": "GDPR", "mode": "strict", "style": "blackout"},
                           headers=AUTH)
    assert response.status_code == 200
    assert response.json()["state"] == "queued"
    assert response.json()["config"]["mode"] == "strict"


def test_scan_runs_and_reports_status(client):
    scan_id = new_scan(client, [("a.txt", CONTENT), ("b.txt", b"nothing here\n")])
    client.post(f"/v1/upload-scans/{scan_id}/start", json={"pack": "GDPR"}, headers=AUTH)
    run_worker()
    scan = client.get(f"/v1/upload-scans/{scan_id}", headers=AUTH).json()
    assert scan["state"] == "completed"
    assert [(f["name"], f["stage"], f["findings_count"]) for f in scan["files"]] == [
        ("a.txt", "done", 1), ("b.txt", "done", 0)]
    assert "alex.morgan" not in json.dumps(scan)
    listed = client.get("/v1/upload-scans", headers=AUTH).json()["scans"]
    assert [s["id"] for s in listed] == [scan_id]
    assert listed[0]["progress"] == {"files_finished": 2, "findings": 1, "percent": 100}


def test_control_errors_are_codes(client):
    scan_id = new_scan(client)
    client.post(f"/v1/upload-scans/{scan_id}/start", json={"pack": "GDPR"}, headers=AUTH)
    pause = client.post(f"/v1/upload-scans/{scan_id}/control", json={"action": "pause"},
                        headers=AUTH)
    assert (pause.status_code, pause.json()["detail"]) == (409, "invalid_transition")
    stop = client.post(f"/v1/upload-scans/{scan_id}/control", json={"action": "stop"},
                       headers=AUTH)
    assert stop.json()["state"] == "stopped"
    assert client.get("/v1/upload-scans/nope", headers=AUTH).status_code == 404


# PRD R8
def test_downloads_come_from_the_latest_run(client):
    scan_id = new_scan(client)
    client.post(f"/v1/upload-scans/{scan_id}/start", json={"pack": "GDPR"}, headers=AUTH)
    run_worker()
    base = f"/v1/upload-scans/{scan_id}/redactions"
    assert client.get(base, headers=AUTH).status_code == 404  # nothing approved yet

    up = api.app.state.uploads
    up.redactions.approve(scan_id, "alex", "label",
                          up.store.snapshot_hashes(scan_id, "label"), {})
    up.redactions.run_once()
    latest = client.get(base, headers=AUTH).json()
    assert latest["approved_by"] == "alex"
    [file] = latest["files"]
    assert (file["status"], file["downloadable"]) == ("verified", True)
    assert "output_key" not in file

    one = client.get(f"{base}/files/{file['scan_file_id']}", headers=AUTH)
    assert one.status_code == 200
    assert "redacted-notes.txt" in one.headers["content-disposition"]
    assert b"alex.morgan" not in one.content and b"[EMAIL ADDRESS]" in one.content

    archive = client.get(f"{base}/archive", headers=AUTH)
    assert archive.headers["content-type"] == "application/zip"
    members = zipfile.ZipFile(io.BytesIO(archive.content))
    assert members.namelist() == ["notes.txt"]
    assert members.read("notes.txt") == one.content
    assert client.get(f"{base}/files/nope", headers=AUTH).status_code == 404


def test_health_reports_the_worker(client, monkeypatch):
    assert client.get("/v1/health").status_code == 401
    assert client.get("/v1/health", headers=AUTH).json()["worker"] == "never_seen"
    up = api.app.state.uploads
    make_worker(up.store, up.storage).heartbeat()
    health = client.get("/v1/health", headers=AUTH).json()
    assert (health["api"], health["worker"]) == ("ok", "ok")
    monkeypatch.setattr(api.time, "time", lambda: (health["worker_last_seen_ms"] + 31_000) / 1000)
    assert client.get("/v1/health", headers=AUTH).json()["worker"] == "stale"
    monkeypatch.setattr(api.app.state, "uploads", None)
    assert client.get("/v1/health", headers=AUTH).json()["worker"] == "not_configured"


def test_delete_files_only_when_idle(client):
    scan_id = new_scan(client)
    client.post(f"/v1/upload-scans/{scan_id}/start", json={"pack": "GDPR"}, headers=AUTH)
    busy = client.delete(f"/v1/upload-scans/{scan_id}/files", headers=AUTH)
    assert (busy.status_code, busy.json()["detail"]) == (409, "scan_busy")  # queued
    run_worker()
    deleted = client.delete(f"/v1/upload-scans/{scan_id}/files", headers=AUTH)
    assert deleted.status_code == 200
    assert deleted.json()["files_state"] == "deleted"
    assert client.delete("/v1/upload-scans/nope/files", headers=AUTH).status_code == 404


def test_ui_writes_need_the_csrf_header(client):
    no_header = {"X-API-Key": KEY}
    response = client.post("/v1/upload-scans", json={"name": "Q3"}, headers=no_header)
    assert (response.status_code, response.json()["detail"]) == (403, "csrf_header_required")
    assert client.get("/v1/upload-scans", headers=no_header).status_code == 200  # reads are fine
    wrong = client.post("/v1/upload-scans", json={"name": "Q3"},
                        headers={**no_header, "X-PII-CSRF": "yes"})
    assert wrong.status_code == 403


def test_remove_a_file_from_a_draft(client):
    scan_id = client.post("/v1/upload-scans", json={"name": "Q3"}, headers=AUTH).json()["id"]
    first = upload(client, scan_id, "a.txt").json()
    second = upload(client, scan_id, "b.txt").json()
    up = api.app.state.uploads
    key = next(f["storage_key"] for f in up.store.list_scan_files(scan_id)
               if f["id"] == first["id"])
    removed = client.delete(f"/v1/upload-scans/{scan_id}/files/{first['id']}", headers=AUTH)
    assert removed.status_code == 200
    assert [f["name"] for f in removed.json()["files"]] == ["b.txt"]
    assert removed.json()["files_total"] == 1
    assert not (Path(os.environ["PII_DATA_DIR"]) / key).exists()  # encrypted object gone
    third = upload(client, scan_id, "c.txt").json()  # no position clash after a removal
    assert third["ordinal"] > second["ordinal"]
    assert client.delete(f"/v1/upload-scans/{scan_id}/files/nope",
                         headers=AUTH).status_code == 404

    client.post(f"/v1/upload-scans/{scan_id}/start", json={"pack": "GDPR"}, headers=AUTH)
    late = client.delete(f"/v1/upload-scans/{scan_id}/files/{second['id']}", headers=AUTH)
    assert (late.status_code, late.json()["detail"]) == (409, "scan_not_draft")


# PRD C10
def test_results_and_rescan_routes(client):
    scan_id = new_scan(client)
    client.post(f"/v1/upload-scans/{scan_id}/start", json={"pack": "GDPR", "mode": "strict"},
                headers=AUTH)
    run_worker()
    body = client.get(f"/v1/upload-scans/{scan_id}/results", headers=AUTH).json()
    assert set(body) >= {"totals", "by_type", "files", "coverage", "run", "expires_ms"}
    assert "alex.morgan" not in json.dumps(body)

    again = client.post(f"/v1/upload-scans/{scan_id}/rescan", json={"mode": "balanced"}, headers=AUTH)
    assert again.status_code == 200
    assert (again.json()["state"], again.json()["config"]["mode"]) == ("queued", "balanced")
    busy = client.post(f"/v1/upload-scans/{scan_id}/rescan", json={}, headers=AUTH)
    assert (busy.status_code, busy.json()["detail"]) == (409, "invalid_transition")


# PRD R8
def test_report_download_has_counts_and_survives_file_deletion(client):
    """Download Report (TODOS.md): the delete dialog says "Counts and the report stay"."""
    scan_id = new_scan(client, files=(("notes.txt", CONTENT), ("=cmd.txt", CONTENT)))
    path = f"/v1/upload-scans/{scan_id}"
    client.post(f"{path}/start", json={"pack": "GDPR", "mode": "balanced"}, headers=AUTH)
    run_worker()

    response = client.get(f"{path}/report", headers=AUTH)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert [row["section"] for row in rows] == ["total", "data_type", "file", "file"]
    assert (rows[0]["detected"], rows[0]["awaiting"]) == ("2", "2")
    assert (rows[1]["name"], rows[1]["detected"]) == ("EMAIL", "2")
    assert (rows[2]["name"], rows[2]["coverage"], rows[2]["redaction"]) == (
        "notes.txt", "scanned", "awaiting")
    assert rows[3]["name"] == "'=cmd.txt"  # a spreadsheet must not run a file name
    assert "alex.morgan" not in response.text

    assert client.delete(f"{path}/files", headers=AUTH).status_code < 300
    after = list(csv.DictReader(io.StringIO(client.get(f"{path}/report", headers=AUTH).text)))
    assert [row["name"] for row in after[2:]] == ["File 1.txt", "File 2.txt"]
    assert [row["detected"] for row in after] == [row["detected"] for row in rows]
    assert client.get("/v1/upload-scans/nope/report", headers=AUTH).status_code == 404


def test_rescan_of_only_unscanned_files_keeps_the_settings(client):
    scan_id = new_scan(client)
    path = f"/v1/upload-scans/{scan_id}"
    client.post(f"{path}/start", json={"pack": "GDPR", "mode": "strict"}, headers=AUTH)
    client.post(f"{path}/control", json={"action": "stop"}, headers=AUTH)  # nothing scanned

    mixed = client.post(f"{path}/rescan", json={"only": "not_scanned", "mode": "balanced"},
                        headers=AUTH)
    assert (mixed.status_code, mixed.json()["detail"]) == (422, "mode_not_allowed_with_only")
    again = client.post(f"{path}/rescan", json={"only": "not_scanned"}, headers=AUTH)
    assert (again.status_code, again.json()["state"], again.json()["config"]["mode"]) == (
        200, "queued", "strict")
    run_worker()
    nothing = client.post(f"{path}/rescan", json={"only": "not_scanned"}, headers=AUTH)
    assert (nothing.status_code, nothing.json()["detail"]) == (409, "nothing_to_scan")


def test_large_files_of_streamed_types_are_admitted(client):
    scan_id = client.post("/v1/upload-scans", json={"name": "Q3"}, headers=AUTH).json()["id"]
    body = CONTENT * (MAX_BYTES // len(CONTENT) + 1)
    assert len(body) > MAX_BYTES
    response = upload(client, scan_id, name="big.csv", body=body)
    assert (response.status_code, response.json()["size_bytes"]) == (201, len(body))


# PRD U5
def test_one_upload_has_a_total_size_limit(client, monkeypatch):
    monkeypatch.setattr(api, "UPLOAD_MAX_BYTES", len(CONTENT) * 2)
    monkeypatch.setattr(store_mod, "UPLOAD_MAX_BYTES", len(CONTENT) * 2)
    scan_id = client.post("/v1/upload-scans", json={"name": "Q3"}, headers=AUTH).json()["id"]
    assert upload(client, scan_id).status_code == 201
    assert upload(client, scan_id).status_code == 201
    third = upload(client, scan_id)
    assert (third.status_code, third.json()["detail"]) == (413, "upload_size_limit")
    # The store enforces it too, so two uploads racing past the route's check
    # can't both land; the rejected object is deleted.
    monkeypatch.setattr(api, "UPLOAD_MAX_BYTES", 10 ** 12)
    before = {p for p in Path(os.environ["PII_DATA_DIR"]).rglob("*") if p.is_file()}
    raced = upload(client, scan_id)
    assert (raced.status_code, raced.json()["detail"]) == (413, "upload_size_limit")
    after = {p for p in Path(os.environ["PII_DATA_DIR"]).rglob("*") if p.is_file()}
    assert after == before


# web W7 (PRD U4): the person may continue to Configure while files still upload. A file in
# flight holds its room in the upload's size limit and keeps the scan from starting; one that
# fails or goes silent holds nothing.
def test_a_scan_waits_for_its_uploads_and_counts_their_room(client, monkeypatch):
    store = api.app.state.uploads.store
    clock = {"now": 1_800_000_000_000}
    monkeypatch.setattr(store, "clock", lambda: clock["now"])
    monkeypatch.setattr(store_mod, "UPLOAD_MAX_BYTES", len(CONTENT) * 3)
    scan_id = new_scan(client)
    in_flight = store.reserve_upload(scan_id, len(CONTENT))  # a second file, still sending
    start = lambda: client.post(f"/v1/upload-scans/{scan_id}/start", json={"pack": "GDPR"},  # noqa: E731
                                headers=AUTH)
    refused = start()
    assert (refused.status_code, refused.json()["detail"]) == (409, "uploads_in_progress")
    # Its room is held: a third file fits, a fourth would not.
    assert upload(client, scan_id).status_code == 201
    over = upload(client, scan_id)
    assert (over.status_code, over.json()["detail"]) == (413, "upload_size_limit")

    clock["now"] += store_mod.UPLOAD_RESERVATION_TTL_MS - 1_000
    store.touch_upload(in_flight)  # still sending: renewed
    clock["now"] += store_mod.UPLOAD_RESERVATION_TTL_MS - 1_000
    assert start().json()["detail"] == "uploads_in_progress"
    clock["now"] += 2_000  # silent past its time: given up, it holds nothing
    assert upload(client, scan_id).status_code == 201
    assert start().status_code == 200

    # An upload that fails releases its room at once.
    scan_id = client.post("/v1/upload-scans", json={"name": "Q4"}, headers=AUTH).json()["id"]
    short = upload(client, scan_id, body=CONTENT, **{"Content-Length": str(len(CONTENT) + 5)})
    assert short.status_code == 400
    with store.engine.connect() as conn:
        held = conn.execute(store_mod.sa.select(store_mod.upload_reservations)
                            .where(store_mod.upload_reservations.c.scan_id == scan_id)).all()
    assert held == []


# PRD U9 (web W7): the upload is named by the person, and renamed later.
def test_an_upload_is_named_and_renamed(client):
    scan_id = new_scan(client)
    renamed = client.patch(f"/v1/upload-scans/{scan_id}", json={"name": "  Branch KYC files "},
                           headers=AUTH)
    assert (renamed.status_code, renamed.json()["name"]) == (200, "Branch KYC files")
    assert client.get(f"/v1/upload-scans/{scan_id}", headers=AUTH).json()["name"] == "Branch KYC files"
    assert client.patch(f"/v1/upload-scans/{scan_id}", json={"name": ""}, headers=AUTH).status_code == 422
    missing = client.patch("/v1/upload-scans/nope", json={"name": "x"}, headers=AUTH)
    assert (missing.status_code, missing.json()["detail"]) == (404, "scan_not_found")


# Regression: the list stopped at 200 scans with no signal, so older scans (some
# still holding files) silently vanished from the Scans screen. Found by /review
# on 2026-11-14 (PR #1).
def test_scan_list_says_when_it_is_cut_short(client, monkeypatch):
    monkeypatch.setattr(api, "SCAN_LIST_LIMIT", 2)
    for name in ("one", "two"):
        client.post("/v1/upload-scans", json={"name": name}, headers=AUTH)
    body = client.get("/v1/upload-scans", headers=AUTH).json()
    assert (len(body["scans"]), body["truncated"]) == (2, False)
    client.post("/v1/upload-scans", json={"name": "three"}, headers=AUTH)
    body = client.get("/v1/upload-scans", headers=AUTH).json()
    assert (len(body["scans"]), body["truncated"]) == (2, True)
    assert [s["name"] for s in body["scans"]] == ["three", "two"]  # newest first


# Regression: the stored copy was read lazily inside the streaming response, so a
# missing or corrupt object failed after "200" had been sent (a reset or truncated
# body). Found by /review on 2026-11-14 (PR #1).
def test_a_missing_redacted_copy_fails_before_the_download_starts(client):
    scan_id = new_scan(client)
    client.post(f"/v1/upload-scans/{scan_id}/start", json={"pack": "GDPR"}, headers=AUTH)
    run_worker()
    up = api.app.state.uploads
    up.redactions.approve(scan_id, "alex", "label", up.store.snapshot_hashes(scan_id, "label"), {})
    up.redactions.run_once()
    [file] = up.redactions.outputs(scan_id)["files"]
    up.storage.delete(file["output_key"])  # e.g. removed by a concurrent delete

    base = f"/v1/upload-scans/{scan_id}/redactions"
    one = client.get(f"{base}/files/{file['scan_file_id']}", headers=AUTH)
    assert (one.status_code, one.json()["detail"]) == (404, "storage_object_missing")
    archive = client.get(f"{base}/archive", headers=AUTH)
    assert (archive.status_code, archive.json()["detail"]) == (404, "storage_object_missing")


# Regression: upload_file is async but encrypted, wrote and fsynced each chunk and
# made its store calls on the event loop, so one large upload stalled every other
# request (polling, health, downloads). Found by /review on 2026-11-14 (PR #1).
def test_upload_does_its_blocking_work_off_the_event_loop(client, monkeypatch):
    import asyncio

    from pii_app.store import storage as storage_mod

    on_loop = []

    def running_loop() -> bool:
        try:
            asyncio.get_running_loop()
            return True
        except RuntimeError:
            return False

    def watch(cls, name):
        real = getattr(cls, name)

        def wrapper(self, *args, **kwargs):
            on_loop.append((name, running_loop()))
            return real(self, *args, **kwargs)

        monkeypatch.setattr(cls, name, wrapper)

    watch(storage_mod.ObjectWriter, "write")
    watch(storage_mod.ObjectWriter, "__exit__")
    watch(store_mod.Store, "add_scan_file")
    watch(store_mod.Store, "list_scan_files")
    scan_id = client.post("/v1/upload-scans", json={"name": "Q3"}, headers=AUTH).json()["id"]
    on_loop.clear()
    assert upload(client, scan_id).status_code == 201
    assert {name for name, _ in on_loop} >= {"write", "__exit__", "add_scan_file",
                                             "list_scan_files"}
    assert [name for name, loop in on_loop if loop] == []


# Test gap from /review on 2026-11-14 (PR #1): only GET /v1/upload-scans was
# checked for 401. Every upload-scan route must refuse a request without a key.
ROUTES_NEEDING_A_KEY = [
    ("POST", "/v1/upload-scans"), ("GET", "/v1/upload-scans"), ("GET", "/v1/health"),
    ("PATCH", "/v1/upload-scans/s"),  # PRD U9, web W7
    ("DELETE", "/v1/upload-scans/s/files"), ("GET", "/v1/upload-scans/s"),
    ("PUT", "/v1/upload-scans/s/files"), ("DELETE", "/v1/upload-scans/s/files/f"),
    ("POST", "/v1/upload-scans/s/uploads"), ("GET", "/v1/upload-scans/s/uploads/u"),  # web W20
    ("PATCH", "/v1/upload-scans/s/uploads/u"), ("DELETE", "/v1/upload-scans/s/uploads/u"),
    ("POST", "/v1/upload-scans/s/start"), ("POST", "/v1/upload-scans/s/control"),
    ("GET", "/v1/upload-scans/s/results"), ("POST", "/v1/upload-scans/s/rescan"),
    ("POST", "/v1/upload-scans/s/files/f/retry"),  # web W16
    ("GET", "/v1/upload-scans/s/report"), ("GET", "/v1/upload-scans/s/report.pdf"),  # web W17
    ("GET", "/v1/notices"),  # web W17
    ("GET", "/v1/upload-scans/s/redacted-log"), ("GET", "/v1/upload-scans/s/redacted-log.csv"),  # web W13
    ("GET", "/v1/upload-scans/s/redactions"), ("GET", "/v1/upload-scans/s/redactions/files/f"),
    ("GET", "/v1/upload-scans/s/redactions/files/f/receipt"),  # web W55
    ("GET", "/v1/upload-scans/s/redactions/files/f/receipt.pdf"),
    ("GET", "/v1/upload-scans/s/redactions/archive"), ("GET", "/v1/upload-scans/s/preview"),
    ("PUT", "/v1/upload-scans/s/decisions/types/EMAIL"),
    ("DELETE", "/v1/upload-scans/s/decisions/types/EMAIL"),
    ("PUT", "/v1/upload-scans/s/decisions/findings/o"), ("POST", "/v1/upload-scans/s/approve"),
    ("PUT", "/v1/upload-scans/s/redaction-style"),  # web W32
    ("POST", "/v1/upload-scans/s/files/f/detection-preview"),  # gap T74
    ("GET", "/v1/upload-scans/s/files/f/document"),  # web W33
    ("GET", "/v1/upload-scans/s/files/f/pages/{page}"),  # web W40
    ("GET", "/v1/catalog"), ("GET", "/v1/limits"), ("POST", "/v1/scans"),
    ("PUT", "/v1/findings/x/suppression"), ("DELETE", "/v1/findings/x/suppression"),
    ("GET", "/v1/sources/share/suppressions"), ("POST", "/v1/lookup"), ("POST", "/v1/lookup/person"),
    ("POST", "/v1/detokenize"), ("POST", "/v1/vault/erase"),  # gap T26c
    ("GET", "/v1/lookups"), ("GET", "/v1/session"), ("DELETE", "/v1/session"),
    ("GET", "/v1/policies"), ("POST", "/v1/policies"), ("DELETE", "/v1/policies/p"),
    ("GET", "/v1/custom-types"), ("POST", "/v1/custom-types"), ("DELETE", "/v1/custom-types/c"),
    ("PUT", "/v1/policies/p"), ("PUT", "/v1/custom-types/c"), ("POST", "/v1/custom-types/try"),  # web W50, W51
    ("GET", "/v1/overview"),  # web W26
    ("GET", "/v1/findings"), ("GET", "/v1/findings/export"),  # web W25
    ("GET", "/v1/findings/uploads/x"), ("GET", "/v1/sources"),  # web W22
    ("GET", "/v1/reports"), ("POST", "/v1/reports"), ("GET", "/v1/reports/r/download"),  # web W21
    ("GET", "/v1/redaction"),  # web W28
    ("GET", "/v1/folders"), ("GET", "/v1/folder-sources"), ("POST", "/v1/folder-sources"),
    ("POST", "/v1/folder-sources/n/scan"), ("DELETE", "/v1/folder-sources/n"),  # gap T59
    ("GET", "/v1/source-runs"), ("POST", "/v1/source-runs/{run_id}/control"),  # web W41
    ("GET", "/v1/source-forms"), ("POST", "/v1/source-tests"),  # web W24
    ("POST", "/v1/oauth/sign-ins"), ("POST", "/v1/oauth/sign-ins/{state}/finish"),  # web W43c
    ("GET", "/v1/oauth/sign-ins/{state}"),
    ("GET", "/v1/saved-sources"), ("POST", "/v1/saved-sources"), ("PUT", "/v1/saved-sources/n"),
    ("POST", "/v1/saved-sources/n/test"), ("POST", "/v1/saved-sources/n/scan"),
    ("DELETE", "/v1/saved-sources/n/scan"),  # web W92
    ("PUT", "/v1/saved-sources/n/scan-schedule"),  # web W93
    ("PUT", "/v1/saved-sources/n/data-class"),  # gap T112
    ("DELETE", "/v1/saved-sources/n"), ("GET", "/v1/saved-sources/n/events"),
    ("PUT", "/v1/saved-sources/n/schedule"), ("POST", "/v1/sources/n/scan"),  # web W23
    ("PUT", "/v1/sources/n/owner"),  # web W61
    ("POST", "/v1/sources/n/revoke"),  # sap R18
    ("GET", "/v1/applications"), ("POST", "/v1/applications"),  # web W119
    ("PUT", "/v1/applications/a"), ("DELETE", "/v1/applications/a"), ("PUT", "/v1/sources/n/context"),
    ("GET", "/v1/inventory"), ("GET", "/v1/inventory/sources/n"), ("GET", "/v1/inventory/export"),  # web W62
    ("GET", "/v1/inventory/sources/n/objects"),  # web W113
    ("GET", "/v1/inventory/objects"), ("GET", "/v1/inventory/uploads"),  # web W114
    ("GET", "/v1/inventory/sources/n/elements"),  # web W121
    ("GET", "/v1/inventory/sources/n/report"),  # web W134
    ("PUT", "/v1/inventory/sources/n/elements/review"),  # web W121
]
# Signing in is the one route that takes no key header or cookie: the key is its body.
PUBLIC_ROUTES = [("POST", "/v1/session")]


@pytest.mark.parametrize("method, path", ROUTES_NEEDING_A_KEY)
def test_every_route_needs_a_key(client, method, path):
    headers = {"X-PII-CSRF": "1", "X-File-Name": "a.txt"}  # past the CSRF check, no key
    response = client.request(method, path, headers=headers, content=b"x" if method == "PUT" else None)
    assert response.status_code == 401, (method, path, response.status_code)


def test_the_route_list_covers_every_v1_route():
    """A new route must be added to ROUTES_NEEDING_A_KEY (or this fails)."""
    names = {"{scan_id}": "s", "{scan_file_id}": "f", "{entity}": "EMAIL", "{occurrence_id}": "o",
             "{finding_id}": "x", "{scope}": "uploads", "{source}": "share", "{policy_id}": "p", "{custom_type_id}": "c", "{report_id}": "r",
             "{name}": "n", "{upload_id}": "u", "{application_id}": "a"}
    routes = set()
    for route in api.app.routes:
        if not route.path.startswith("/v1/"):
            continue
        path = route.path
        for template, value in names.items():
            path = path.replace(template, value)
        routes |= {(method, path) for method in route.methods if method != "HEAD"}
    assert routes == set(ROUTES_NEEDING_A_KEY) | set(PUBLIC_ROUTES)


# Regression: upload names could hold invisible control and format characters
# (bidi overrides, zero-width), so "invoice<RLO>fdp.txt" displays as
# "invoicetxt.pdf" in the UI, ZIP members and Content-Disposition. Found by
# /review on 2026-11-14 (PR #1).
@pytest.mark.parametrize("name", [
    "invoice‮fdp.txt",   # right-to-left override
    "report⁦x⁩.txt",  # bidi isolate
    "notes​.txt",        # zero-width space
    "line\nbreak.txt",        # control character
    "bell\x07.txt",
])
def test_names_with_invisible_characters_are_refused(client, name):
    from pii_app.extract.core import validate_filename
    from pii_app.schema import ScanError

    with pytest.raises(ScanError) as caught:
        validate_filename(name)
    assert caught.value.code == "invalid_filename"
    scan_id = client.post("/v1/upload-scans", json={"name": "Q3"}, headers=AUTH).json()["id"]
    response = upload(client, scan_id, name=quote(name))
    assert (response.status_code, response.json()["detail"]) == (422, "invalid_filename")


def test_ordinary_unicode_names_are_still_accepted():
    from pii_app.extract.core import validate_filename

    for name in ("résumé.txt", "रिपोर्ट.csv", "报告 2026 (final).xlsx", "Q3 – notes.txt"):
        assert validate_filename(name)


# PRD U9
def test_a_scan_keeps_the_name_it_was_given(client):
    scan_id = new_scan(client)
    assert client.get(f"/v1/upload-scans/{scan_id}", headers=AUTH).json()["name"] == "Q3 records"


def test_findings_page_after_a_row(client):
    """gap T132 (infra T10): GET /v1/findings?after=<id> gives the page after that row;
    an id that is no row is refused, never read as the first page."""
    scan_id = new_scan(client, (("notes.txt", CONTENT), ("more.txt", CONTENT)))
    client.post(f"/v1/upload-scans/{scan_id}/start", json={"pack": "GDPR"}, headers=AUTH)
    run_worker()
    whole = client.get("/v1/findings?status=all", headers=AUTH).json()
    assert len(whole["rows"]) == 2 and whole["next_after"] is None
    first = client.get("/v1/findings?status=all&limit=1", headers=AUTH).json()
    assert first["next_after"] == whole["rows"][0]["id"]
    second = client.get(f"/v1/findings?status=all&limit=1&after={first['next_after']}",
                        headers=AUTH).json()
    assert [r["id"] for r in second["rows"]] == [whole["rows"][1]["id"]]
    response = client.get("/v1/findings?status=all&after=no-such-id", headers=AUTH)
    assert (response.status_code, response.json()["detail"]) == (400, "after_not_found")
