"""Upload-scan worker (T3, eng D7/D16): claim, per-file child extraction with
limits, pause/resume/stop, failures that never stop the scan, and no stored
values."""

import os
import threading
import time

import pytest
import sqlalchemy as sa

from pii_app import store as store_mod
from pii_app.keys import KeyRing
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.storage import EncryptedStorage
from pii_app.store import Store, StoreError, UploadedFile
from pii_app.worker import ScanWorker

EMAIL_TEXT = b"Contact alex.morgan@example.com for the invoice.\n"


# Child targets must be module-level so the spawned process can import them.
def slow_child(conn, data, extension, settings, memory_mb):
    time.sleep(60)


def crashing_child(conn, data, extension, settings, memory_mb):
    os._exit(3)


@pytest.fixture
def env(tmp_path):
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    storage = EncryptedStorage(tmp_path / "data", bytes(range(32)))
    yield store, storage
    store.close()


def make_worker(store, storage, child_target=None, timeout=30):
    settings = Settings(provider="none", ocr=False, file_timeout_seconds=timeout)
    kwargs = {"child_target": child_target} if child_target else {}
    return ScanWorker(store, storage, Pipeline(), KeyRing("k1", {"k1": b"k" * 32}), settings,
                      poll_seconds=0.1, **kwargs)


def make_scan(store, storage, contents: list[bytes], extension=".txt") -> str:
    scan_id = store.create_draft_scan("Q3 records", "alex", retention_days=7)
    for index, data in enumerate(contents):
        with storage.writer(scan_id) as writer:
            writer.write(data)
        stored = writer.result
        store.add_scan_file(scan_id, UploadedFile(
            display_name=f"file-{index}{extension}", extension=extension,
            size_bytes=stored.size_bytes, content_sha256=stored.sha256,
            storage_key=stored.storage_key))
    store.queue_scan(scan_id, {"pack": "DPDP_INDIA"}, "cfg")
    return scan_id


def test_scan_completes_and_records_positions_not_values(env):
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT, b"nothing sensitive here\n"])
    worker = make_worker(store, storage)
    assert worker.run_once() is True
    assert store.get_scan(scan_id)["state"] == "completed"
    files = store.list_scan_files(scan_id)
    assert [f["stage"] for f in files] == ["done", "done"]
    assert [f["coverage"] for f in files] == ["scanned", "scanned"]
    found = store.list_occurrences(files[0]["id"])
    assert [o["entity"] for o in found] == ["EMAIL"]
    assert found[0]["segment_end"] > found[0]["segment_start"]
    # No column anywhere holds the detected value.
    with store.engine.connect() as conn:
        for table in (store_mod.occurrences, store_mod.scan_files, store_mod.findings,
                      store_mod.assets, store_mod.scans):
            for row in conn.execute(sa.select(table)).all():
                assert "alex.morgan" not in repr(tuple(row))
    assert worker.run_once() is False  # nothing left queued


def test_failed_file_does_not_stop_the_scan(env):
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    first = store.list_scan_files(scan_id)[0]
    os.remove(storage.root / first["storage_key"])
    make_worker(store, storage).run_once()
    files = store.list_scan_files(scan_id)
    assert (files[0]["stage"], files[0]["coverage"], files[0]["error_code"]) == (
        "failed", "failed", "storage_object_missing")
    assert files[1]["stage"] == "done"
    assert store.get_scan(scan_id)["state"] == "completed"


def test_file_over_time_limit_fails_alone(env):
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT])
    make_worker(store, storage, child_target=slow_child, timeout=1).run_once()
    file = store.list_scan_files(scan_id)[0]
    assert (file["stage"], file["error_code"]) == ("failed", "file_time_limit")
    assert store.get_scan(scan_id)["state"] == "completed"


def test_child_crash_is_reported_not_hidden(env):
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT])
    make_worker(store, storage, child_target=crashing_child).run_once()
    file = store.list_scan_files(scan_id)[0]
    assert (file["stage"], file["error_code"]) == ("failed", "extraction_crashed")


def _control_soon(store, scan_id, action, delay=1.5):
    timer = threading.Timer(delay, store.request_control, args=(scan_id, action))
    timer.start()
    return timer


def test_pause_interrupts_the_file_and_resume_restarts_it(env):
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    timer = _control_soon(store, scan_id, "pause")
    make_worker(store, storage, child_target=slow_child).run_once()
    timer.join()
    assert store.get_scan(scan_id)["state"] == "paused"
    assert [f["stage"] for f in store.list_scan_files(scan_id)] == ["queued", "queued"]

    assert store.request_control(scan_id, "resume") == "queued"
    make_worker(store, storage).run_once()
    assert store.get_scan(scan_id)["state"] == "completed"
    assert [f["stage"] for f in store.list_scan_files(scan_id)] == ["done", "done"]


def test_stop_marks_the_in_flight_and_remaining_files_not_scanned(env):
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    timer = _control_soon(store, scan_id, "stop")
    make_worker(store, storage, child_target=slow_child).run_once()
    timer.join()
    assert store.get_scan(scan_id)["state"] == "stopped"
    files = store.list_scan_files(scan_id)
    assert [(f["stage"], f["coverage"]) for f in files] == [
        ("not_scanned", "not_scanned"), ("not_scanned", "not_scanned")]


def test_control_transitions(env):
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT])
    with pytest.raises(StoreError):
        store.request_control(scan_id, "pause")  # queued scans cannot pause
    assert store.request_control(scan_id, "stop") == "stopped"
    assert store.list_scan_files(scan_id)[0]["stage"] == "not_scanned"
    with pytest.raises(StoreError):
        store.request_control(scan_id, "resume")
    with pytest.raises(StoreError):
        store.request_control(scan_id, "explode")


def test_draft_rules(env):
    store, storage = env
    scan_id = store.create_draft_scan("empty", "alex", retention_days=7)
    with pytest.raises(StoreError) as error:
        store.queue_scan(scan_id, {}, "cfg")
    assert error.value.code == "scan_has_no_files"
    queued = make_scan(store, storage, [EMAIL_TEXT])
    with pytest.raises(StoreError) as error:
        store.add_scan_file(queued, UploadedFile("x.txt", ".txt", 1, "0" * 64, "k"))
    assert error.value.code == "scan_not_draft"


def test_worker_heartbeat_is_visible(env):
    store, storage = env
    assert store.worker_last_seen() is None
    make_worker(store, storage).heartbeat()
    assert store.worker_last_seen() is not None


def test_partly_scanned_file_records_where_and_why(env):
    from test_scan_document import two_page_pdf

    store, storage = env
    scan_id = make_scan(store, storage, [two_page_pdf()], extension=".pdf")
    make_worker(store, storage).run_once()
    [file] = store.list_scan_files(scan_id)
    assert (file["stage"], file["coverage"]) == ("done", "partial")
    assert file["coverage_reasons"] == [
        {"code": "page_without_text_ocr_off", "locus": "pdf/page/2", "detail": None}]
    assert [o["entity"] for o in store.list_occurrences(file["id"])] == ["EMAIL"]
    assert store.get_scan(scan_id)["state"] == "completed"


def test_failure_reasons_are_structured(env):
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT])
    make_worker(store, storage, child_target=crashing_child).run_once()
    assert store.list_scan_files(scan_id)[0]["coverage_reasons"] == [
        {"code": "extraction_crashed", "locus": None, "detail": None}]


def _entities(store, scan_id):
    file = store.list_scan_files(scan_id)[0]
    return sorted(o["entity"] for o in store.list_occurrences(file["id"]))


def test_configure_choices_decide_what_is_kept(env):
    store, storage = env
    text = b"Phone: +91 98765 43210, email alex.morgan@example.com\n"

    def scanned(config):
        scan_id = store.create_draft_scan("Q3", "alex", retention_days=7)
        with storage.writer(scan_id) as writer:
            writer.write(text)
        stored = writer.result
        store.add_scan_file(scan_id, UploadedFile("a.txt", ".txt", stored.size_bytes,
                                                  stored.sha256, stored.storage_key))
        store.queue_scan(scan_id, config, "cfg")
        make_worker(store, storage).run_once()
        return scan_id

    assert _entities(store, scanned({"pack": "GDPR"})) == ["EMAIL", "PHONE"]
    assert _entities(store, scanned({"pack": "GDPR", "data_types": ["EMAIL"]})) == ["EMAIL"]


def test_strict_keeps_only_checksum_or_label_evidence():
    from pii_app.worker import has_evidence

    for code in ("checksum_pass_not_issuance_verified", "luhn_pass_not_issuance_verified",
                 "india_mobile_format_and_label", "label_and_token_only",
                 "format_and_label_only", "column_header_and_format_only",
                 "dictionary_checksum_pass"):
        assert has_evidence(code), code
    for code in ("format_candidate", "international_format_candidate", "ipv4_format_valid",
                 "structure_plausible_not_issuance_verified", "not_validated",
                 "model_candidate", "model_candidate_label_outside_training_set",
                 "luhn_failed_review_possible_ocr", "dictionary_format_only",
                 "validation_failed_review_possible_placeholder_or_ocr"):
        assert not has_evidence(code), code


def test_strict_scan_drops_format_only_findings(env):
    store, storage = env
    scan_id = store.create_draft_scan("Q3", "alex", retention_days=7)
    with storage.writer(scan_id) as writer:
        writer.write(b"Aadhaar: 2345 6789 0124, email alex.morgan@example.com\n")
    stored = writer.result
    store.add_scan_file(scan_id, UploadedFile("a.txt", ".txt", stored.size_bytes, stored.sha256,
                                              stored.storage_key))
    store.queue_scan(scan_id, {"pack": "EVERYTHING", "mode": "strict"}, "cfg")
    make_worker(store, storage).run_once()
    assert _entities(store, scan_id) == ["IN_AADHAAR"]  # checksum kept; bare email format dropped
