"""web W20 (PRD U5, U6): a large file is sent in pieces and resumed after a dropped connection;
an upload holds at most UPLOAD_MAX_FILES files. Invented values only."""

from pathlib import Path

import pytest
from test_upload_api import AUTH, CONTENT, client, upload  # noqa: F401 - client is a fixture

import pii_app.api.routes as api
from pii_app.extract.core import MAX_BYTES, STREAM_MAX_BYTES, UPLOAD_MAX_FILES
from pii_app.store import store as store_mod
from pii_app.store.storage import CHUNK_BYTES

BODY = (CONTENT * (3 * CHUNK_BYTES // len(CONTENT) + 2))[:3 * CHUNK_BYTES + 10]


def new_draft(http):
    return http.post("/v1/upload-scans", json={"name": "Q3"}, headers=AUTH).json()["id"]


def begin(http, scan_id, name="notes.txt", size=len(BODY)):
    return http.post(f"/v1/upload-scans/{scan_id}/uploads", json={"name": name, "size": size},
                       headers=AUTH)


def piece(http, scan_id, upload_id, offset, data):
    return http.patch(f"/v1/upload-scans/{scan_id}/uploads/{upload_id}", content=data,
                        headers={**AUTH, "Upload-Offset": str(offset)})


def status(http, scan_id, upload_id):
    return http.get(f"/v1/upload-scans/{scan_id}/uploads/{upload_id}", headers=AUTH)


def parts(tmp_path: Path) -> list[Path]:
    return [p for p in (tmp_path / "data").rglob(".*.part")]


def test_a_file_sent_in_pieces_resumes_where_the_server_got_to(client, tmp_path):  # noqa: F811
    scan_id = new_draft(client)
    opened = begin(client, scan_id)
    assert opened.status_code == 201
    upload_id = opened.json()["id"]
    assert opened.json() == {"id": upload_id, "offset": 0, "size": len(BODY),
                             "piece_bytes": api.UPLOAD_PIECE_BYTES}
    # A piece and a half arrive before the connection drops: the half is not kept.
    first = piece(client, scan_id, upload_id, 0, BODY[:CHUNK_BYTES + CHUNK_BYTES // 2])
    assert (first.status_code, first.json()["offset"]) == (200, CHUNK_BYTES)
    assert status(client, scan_id, upload_id).json()["offset"] == CHUNK_BYTES
    # A piece from the wrong place is refused; the browser asks where to resume.
    wrong = piece(client, scan_id, upload_id, 0, BODY[:CHUNK_BYTES])
    assert (wrong.status_code, wrong.json()["detail"]) == (409, "upload_offset_mismatch")
    last = piece(client, scan_id, upload_id, CHUNK_BYTES, BODY[CHUNK_BYTES:])
    assert last.status_code == 201
    assert (last.json()["name"], last.json()["size_bytes"]) == ("notes.txt", len(BODY))
    # Stored as a PUT's file is: encrypted, whole, and the open upload is gone.
    up = api.app.state.uploads
    stored = up.store.list_scan_files(scan_id)
    assert [f["id"] for f in stored] == [last.json()["id"]]
    assert up.storage.read_all(stored[0]["storage_key"]) == BODY
    assert parts(tmp_path) == []
    for path in (tmp_path / "data").rglob("*"):
        if path.is_file():
            assert b"alex.morgan" not in path.read_bytes()
    assert status(client, scan_id, upload_id).status_code == 404
    assert client.post(f"/v1/upload-scans/{scan_id}/start", json={"pack": "GDPR"},
                       headers=AUTH).status_code == 200


def test_the_name_is_masked_when_the_upload_opens(client):  # noqa: F811
    scan_id = new_draft(client)
    upload_id = begin(client, scan_id, name="alex.morgan@example.com.txt").json()["id"]
    session = api.app.state.uploads.store.upload_session(upload_id, scan_id)
    assert "alex.morgan" not in session["display_name"]
    assert session["display_name"].endswith(".txt")
    done = piece(client, scan_id, upload_id, 0, BODY)
    assert "alex.morgan" not in done.json()["name"]


def test_opening_an_upload_is_checked_as_a_put_is(client, tmp_path, monkeypatch):  # noqa: F811
    scan_id = new_draft(client)
    assert (begin(client, scan_id, name="a‮txt.exe").status_code) == 422
    for name, size in (("notes.txt", STREAM_MAX_BYTES + 1), ("notes.docx", MAX_BYTES + 1)):
        too_big = begin(client, scan_id, name=name, size=size)
        assert (too_big.status_code, too_big.json()["detail"]) == (413, "file_size_limit")
    assert begin(client, scan_id, size=0).status_code == 422
    monkeypatch.setattr(store_mod, "UPLOAD_MAX_BYTES", len(BODY) * 2 - 1)
    assert begin(client, scan_id).status_code == 201
    full = begin(client, scan_id)
    assert (full.status_code, full.json()["detail"]) == (413, "upload_size_limit")
    assert len(parts(tmp_path)) == 1  # the refused one left nothing
    other = begin(client, "00000000-0000-0000-0000-000000000000")
    assert other.status_code == 404


def test_an_upload_belongs_to_its_scan(client):  # noqa: F811
    scan_id, other = new_draft(client), new_draft(client)
    upload_id = begin(client, scan_id).json()["id"]
    assert status(client, other, upload_id).status_code == 404
    assert piece(client, other, upload_id, 0, BODY).status_code == 404
    assert status(client, scan_id, upload_id).status_code == 200


# web W7's rule, kept: an upload that is sending holds its room and keeps the scan from
# starting; a quiet one holds nothing. web W20: it can still be resumed for an hour.
def test_a_quiet_upload_holds_nothing_and_can_be_resumed_for_an_hour(client, tmp_path, monkeypatch):  # noqa: F811
    store = api.app.state.uploads.store
    clock = {"now": 1_800_000_000_000}
    monkeypatch.setattr(store, "clock", lambda: clock["now"])
    scan_id = new_draft(client)
    assert upload(client, scan_id).status_code == 201
    upload_id = begin(client, scan_id).json()["id"]
    assert piece(client, scan_id, upload_id, 0, BODY[:CHUNK_BYTES]).status_code == 200
    start = lambda: client.post(f"/v1/upload-scans/{scan_id}/start",  # noqa: E731
                                json={"pack": "GDPR"}, headers=AUTH)
    assert start().json()["detail"] == "uploads_in_progress"

    clock["now"] += store_mod.UPLOAD_RESERVATION_TTL_MS + 1  # quiet: its room is free
    monkeypatch.setattr(store_mod, "UPLOAD_MAX_BYTES", len(CONTENT) + len(BODY))
    assert upload(client, scan_id).status_code == 201  # took the room
    refused = piece(client, scan_id, upload_id, CHUNK_BYTES, BODY[CHUNK_BYTES:])
    assert (refused.status_code, refused.json()["detail"]) == (413, "upload_size_limit")
    monkeypatch.setattr(store_mod, "UPLOAD_MAX_BYTES", 10 ** 12)
    clock["now"] += store_mod.UPLOAD_SESSION_TTL_MS - store_mod.UPLOAD_RESERVATION_TTL_MS - 10
    assert piece(client, scan_id, upload_id, CHUNK_BYTES, BODY[CHUNK_BYTES:2 * CHUNK_BYTES]) \
        .json()["offset"] == 2 * CHUNK_BYTES  # resumed within the hour
    clock["now"] += store_mod.UPLOAD_SESSION_TTL_MS + 1
    gone = piece(client, scan_id, upload_id, 2 * CHUNK_BYTES, BODY[2 * CHUNK_BYTES:])
    assert (gone.status_code, gone.json()["detail"]) == (404, "upload_not_found")


def test_an_upload_into_a_started_scan_ends(client, tmp_path, monkeypatch):  # noqa: F811
    store = api.app.state.uploads.store
    clock = {"now": 1_800_000_000_000}
    monkeypatch.setattr(store, "clock", lambda: clock["now"])
    scan_id = new_draft(client)
    assert upload(client, scan_id).status_code == 201
    upload_id = begin(client, scan_id).json()["id"]
    clock["now"] += store_mod.UPLOAD_RESERVATION_TTL_MS + 1
    assert client.post(f"/v1/upload-scans/{scan_id}/start", json={"pack": "GDPR"},
                       headers=AUTH).status_code == 200
    late = piece(client, scan_id, upload_id, 0, BODY)
    assert (late.status_code, late.json()["detail"]) == (409, "scan_not_draft")
    assert parts(tmp_path) == []
    assert status(client, scan_id, upload_id).status_code == 404


def test_cancelling_removes_the_upload(client, tmp_path):  # noqa: F811
    scan_id = new_draft(client)
    upload_id = begin(client, scan_id).json()["id"]
    piece(client, scan_id, upload_id, 0, BODY[:CHUNK_BYTES])
    assert client.delete(f"/v1/upload-scans/{scan_id}/uploads/{upload_id}",
                         headers=AUTH).status_code == 200
    assert parts(tmp_path) == []
    assert status(client, scan_id, upload_id).status_code == 404
    assert client.delete(f"/v1/upload-scans/{scan_id}/uploads/{upload_id}",
                         headers=AUTH).status_code == 404
    assert client.post(f"/v1/upload-scans/{scan_id}/start", json={"pack": "GDPR"},
                       headers=AUTH).json()["detail"] == "scan_has_no_files"


def test_one_piece_at_a_time(client):  # noqa: F811
    scan_id = new_draft(client)
    upload_id = begin(client, scan_id).json()["id"]
    up = api.app.state.uploads
    key = up.store.upload_session(upload_id, scan_id)["storage_key"]
    with up.storage.upload_appender(key, len(BODY)):  # another piece is arriving
        busy = piece(client, scan_id, upload_id, 0, BODY)
    assert (busy.status_code, busy.json()["detail"]) == (409, "upload_busy")
    over = piece(client, scan_id, upload_id, 0, BODY + b"x")
    assert (over.status_code, over.json()["detail"]) == (400, "body_exceeds_declared_length")


# PRD U5: a limit on the number of files, counting those still sending
def test_one_upload_has_a_file_count_limit(client, monkeypatch):  # noqa: F811
    assert client.get("/v1/limits", headers=AUTH).json()["max_upload_files"] == UPLOAD_MAX_FILES == 5_000
    monkeypatch.setattr(store_mod, "UPLOAD_MAX_FILES", 3)
    scan_id = new_draft(client)
    assert upload(client, scan_id).status_code == 201
    assert begin(client, scan_id).status_code == 201  # sending: it counts
    assert upload(client, scan_id).status_code == 201
    for refused in (upload(client, scan_id), begin(client, scan_id)):
        assert (refused.status_code, refused.json()["detail"]) == (413, "upload_file_count_limit")


@pytest.mark.parametrize("offset", ["-1", "x"])
def test_the_offset_is_a_position(client, offset):  # noqa: F811
    scan_id = new_draft(client)
    upload_id = begin(client, scan_id).json()["id"]
    response = client.patch(f"/v1/upload-scans/{scan_id}/uploads/{upload_id}", content=b"x",
                            headers={**AUTH, "Upload-Offset": offset})
    assert response.status_code == 422
