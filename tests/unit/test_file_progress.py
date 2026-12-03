"""web W16 (PRD P5, P6, P9): a file's stage includes reading an image with OCR; its progress
in pages or bytes is saved while it runs; and a failed file can be scanned again with the
scan's settings, the other files keeping their results. Invented values only."""

import shutil

import pytest
from test_preview import NAMED, client, scanned  # noqa: F401  (fixture)
from test_redact_image import encoded, page
from test_redact_pdf import build, text_stream
from test_worker import EMAIL_TEXT, _email_doc, env, make_scan, make_worker  # noqa: F401  (fixture)

import pii_app.api.routes as api
from pii_app import worker as worker_mod
from pii_app.audit.keys import KeyRing
from pii_app.extract import core as extract
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store.store import StoreError


# Child targets must be module-level so the spawned process can import them.
def ocr_child(conn, source, extension, settings, memory_mb):
    conn.send(("progress", {"stage": "reading_image"}))
    conn.send(("progress", {"done": 0, "total": 3, "unit": "pages"}))
    conn.send(("batch", [_email_doc(1)]))
    conn.send(("progress", {"done": 2, "total": 3, "unit": "pages"}))
    conn.send(("progress", {"stage": "extracting"}))
    conn.send(("progress", {"done": "2; drop table", "total": 3, "unit": "pages"}))  # not a count
    conn.send(("progress", {"stage": "anything else"}))  # not a stage
    conn.send(("batch", [_email_doc(2)]))
    conn.send(("ok", {"removals": []}))


def spy(store, monkeypatch):
    stages, progress = [], []
    real_stage, real_progress = store.set_file_stage, store.set_file_progress

    def stage(lease, file_id, value, started=None):
        stages.append(value)
        return real_stage(lease, file_id, value, started)

    def saved(lease, file_id, done, total, unit):
        progress.append((done, total, unit))
        return real_progress(lease, file_id, done, total, unit)

    monkeypatch.setattr(store, "set_file_stage", stage)
    monkeypatch.setattr(store, "set_file_progress", saved)
    return stages, progress


# web W16 (PRD P5, P6): the stage follows the child (reading an image, then the text read
# being detected, then back to reading); its page count is saved; anything else is ignored
def test_the_stage_and_progress_follow_the_child(env, monkeypatch):  # noqa: F811
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT])
    stages, progress = spy(store, monkeypatch)
    monkeypatch.setattr(worker_mod, "PROGRESS_SECONDS", 0.0)
    make_worker(store, storage, child_target=ocr_child).run_once()
    assert stages == ["extracting", "reading_image", "detecting", "reading_image", "extracting",
                      "detecting"]
    assert progress == [(0, 3, "pages"), (2, 3, "pages")]
    [file] = store.list_scan_files(scan_id)
    assert (file["stage"], file["findings_count"]) == ("done", 2)


# web W16: the OCR stage lasts through a run of scanned pages, and ends at a text page
def test_the_ocr_stage_ends_only_at_a_page_read_as_text():
    sent = []

    class Conn:
        def send(self, message):
            sent.append(message[1])

    reading = {"image": False, "page_ocr": False}
    engine = worker_mod._Announcing(lambda image: "text", Conn(), reading)
    worker_mod._page(Conn(), reading, 1, 3)
    engine("page one")  # scanned
    worker_mod._page(Conn(), reading, 2, 3)
    engine("page two")  # scanned too: no change of stage
    worker_mod._page(Conn(), reading, 3, 3)  # page two was read with OCR
    worker_mod._page(Conn(), reading, 4, 4)  # page three was text: OCR is over
    assert sent == [{"done": 0, "total": 3, "unit": "pages"}, {"stage": "reading_image"},
                    {"done": 1, "total": 3, "unit": "pages"}, {"done": 2, "total": 3, "unit": "pages"},
                    {"stage": "extracting"}, {"done": 3, "total": 4, "unit": "pages"}]


# web W16 (PRD P6): extraction says which page of how many it is reading, to a listener only
def test_extraction_reports_its_pages():
    pdf = build([text_stream(["Page one"]), text_stream(["Page two"])])
    heard = []
    token = extract.PAGE_PROGRESS.set(lambda number, total: heard.append((number, total)))
    try:
        extract.extract(pdf, "two.pdf", ocr=False)
    finally:
        extract.PAGE_PROGRESS.reset(token)
    assert heard == [(1, 2), (2, 2)]
    extract.extract(pdf, "two.pdf", ocr=False)  # no listener: nothing reported, nothing fails


# web W16 (PRD P5): a real image is read with OCR, and its stage says so
@pytest.mark.skipif(shutil.which("tesseract") is None, reason="the Tesseract binary is not installed")
def test_an_image_is_read_with_ocr_and_its_stage_says_so(env, monkeypatch):  # noqa: F811
    store, storage = env
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    scan_id = make_scan(store, storage, [encoded(page())], extension=".png")
    stages, progress = spy(store, monkeypatch)
    worker = worker_mod.ScanWorker(store, storage, Pipeline(), KeyRing("k1", {"k1": b"k" * 32}),
                                   Settings(provider="none", ocr=True, file_timeout_seconds=60),
                                   poll_seconds=0.1)
    worker.run_once()
    assert "reading_image" in stages and stages[-1] == "detecting"
    assert (0, 1, "pages") in progress
    assert store.list_scan_files(scan_id)[0]["stage"] == "done"


# web W16 (PRD P9): a failed file is scanned again; the others keep their results
def test_a_failed_file_is_scanned_again_alone(env):  # noqa: F811
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    first, second = store.list_scan_files(scan_id)
    path = storage.root / first["storage_key"]
    kept = path.read_bytes()
    path.unlink()
    make_worker(store, storage).run_once()
    assert store.list_scan_files(scan_id)[0]["stage"] == "failed"
    before = store.list_scan_files(scan_id)[1]
    with pytest.raises(StoreError, match="file_not_failed"):
        store.retry_file(scan_id, second["id"], actor="alex")  # it didn't fail
    path.write_bytes(kept)
    store.retry_file(scan_id, first["id"], actor="alex")
    assert store.get_scan(scan_id)["state"] == "queued"
    retried = store.list_scan_files(scan_id)[0]
    assert (retried["stage"], retried["error_code"], retried["progress_total"]) == ("queued", None, None)
    with pytest.raises(StoreError, match="file_not_failed"):
        store.retry_file(scan_id, first["id"], actor="alex")  # already queued
    make_worker(store, storage).run_once()
    files = store.list_scan_files(scan_id)
    assert files[0]["stage"] == "done" and files[0]["findings_count"] > 0
    assert (files[1]["finished_ms"], files[1]["findings_count"]) == (before["finished_ms"], before["findings_count"])
    assert store.get_scan(scan_id)["state"] == "completed"
    assert ("file_retried", "alex") in [(e["action"], e["actor"]) for e in store.scan_events(scan_id)]


# web W16 (PRD P9): over the API, for a reviewer; a viewer can't
def test_a_reviewer_retries_a_failed_file_over_the_api(client, monkeypatch):  # noqa: F811
    scan_id = scanned(client, [("broken.pdf", b"%PDF-1.4 not really a pdf"), ("notes.txt", EMAIL_TEXT)])
    body = client.get(f"/v1/upload-scans/{scan_id}", headers=NAMED).json()
    broken = next(f for f in body["files"] if f["stage"] == "failed")
    assert {"progress_done", "progress_total", "progress_unit"} <= set(broken)
    url = f"/v1/upload-scans/{scan_id}/files/{broken['id']}/retry"
    roles = {"alex": "viewer"}
    monkeypatch.setattr(api.app.state, "api_roles", roles, raising=False)
    assert client.post(url, headers=NAMED).status_code == 403
    roles["alex"] = "reviewer"
    done = client.post(url, headers=NAMED)
    assert done.status_code == 200, done.text
    assert done.json()["state"] == "queued"
    assert next(f for f in done.json()["files"] if f["id"] == broken["id"])["stage"] == "queued"
    again = client.post(url, headers=NAMED)
    assert (again.status_code, again.json()["detail"]) == (409, "file_not_failed")


# web W98 (PRD P1): the lists show the percent the scan page shows: bytes read, the file in
# hand as far as it has got, and never a file a stop left unscanned
def test_read_percent_is_the_scan_pages_rule():
    from pii_app.store.store import read_percent
    assert read_percent(1, 2, 6000, 10000) == 60
    assert read_percent(1, 2, 9999, 10000) == 99  # one file still to read: not 100
    assert read_percent(2, 2, 10000, 10000) == 100
    assert read_percent(1, 2, 0, 0) == 50  # empty files: by files
    assert read_percent(0, 0, 0, 0) == 0
    assert read_percent(1, 3, 2048, 6144) == 33  # two files a stop left unscanned


def test_scan_progress_gives_the_percent_by_bytes(env):  # noqa: F811
    import sqlalchemy as sa

    from pii_app.store.store import scan_files
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT, EMAIL_TEXT])
    first, second, third = store.list_scan_files(scan_id)
    with store.engine.begin() as conn:
        for row, size, values in (
                (first, 2000, {"stage": "done"}),
                (second, 8000, {"stage": "extracting", "progress_done": 4000,
                                "progress_total": 8000, "progress_unit": "bytes"}),
                (third, 0, {"stage": "queued"})):
            conn.execute(sa.update(scan_files).where(scan_files.c.id == row["id"])
                         .values(size_bytes=size, **values))
    assert store.scan_progress([scan_id])[scan_id] == {
        "files_finished": 1, "findings": 0, "percent": 60}  # (2000 + 4000) / 10000
    with store.engine.begin() as conn:
        conn.execute(sa.update(scan_files).where(scan_files.c.id == second["id"])
                     .values(stage="not_scanned", progress_done=None, progress_total=None))
        conn.execute(sa.update(scan_files).where(scan_files.c.id == third["id"])
                     .values(stage="not_scanned"))
    # a stop: two files never read count nothing, so not "100%"
    assert store.scan_progress([scan_id])[scan_id]["percent"] == 20
