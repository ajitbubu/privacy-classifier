"""Upload-scan worker (ui T3, eng D7/D16): claim, per-file child extraction with
limits, pause/resume/stop, failures that never stop the scan, and no stored
values."""

import os
import threading
import time

import pytest
import sqlalchemy as sa

from pii_app.audit.keys import KeyRing
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.storage import EncryptedStorage
from pii_app.store.store import Store, StoreError, UploadedFile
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


# PRD P9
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


def slow_then_extract_child(conn, source, extension, settings, memory_mb):
    """The real extraction, three seconds late: a window in which the file is in hand."""
    from pii_app import worker

    time.sleep(3)
    worker._extract_child(conn, source, extension, settings, memory_mb)


def sleepy_child(conn, source, extension, settings, memory_mb):
    """A file that would take thirty seconds: only an interrupt ends it in time."""
    time.sleep(30)


# Review of PR #9: a stop by the system (the retention sweep) ends the file in hand at once,
# so expired originals never wait for a large file; a person's stop still finishes it (K3)
def test_a_system_stop_ends_the_file_in_hand_at_once(env):
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    worker = make_worker(store, storage, child_target=sleepy_child)
    running = threading.Thread(target=worker.run_once)
    started = time.monotonic()
    running.start()
    time.sleep(1.5)  # the first file's child is in its thirty-second sleep
    assert store.request_control(scan_id, "stop", "retention sweep", now=True) == "stopping"
    running.join(20)
    assert not running.is_alive() and time.monotonic() - started < 20
    assert store.get_scan(scan_id)["state"] == "stopped"
    assert [f["stage"] for f in store.list_scan_files(scan_id)] == ["not_scanned", "not_scanned"]


# web K23 (review of PR #9): with one worker the retention sweep runs only between scans, so
# the worker stops a scan that expires while it works, ending the file in hand
def test_a_scan_that_expires_while_it_runs_is_stopped_at_once(env):
    import sqlalchemy as sa

    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    with store.engine.begin() as conn:
        conn.execute(sa.update(store_mod.scans).where(store_mod.scans.c.id == scan_id)
                     .values(expires_ms=store.clock() + 1_500))  # expires during the first file
    worker = make_worker(store, storage, child_target=sleepy_child)
    running = threading.Thread(target=worker.run_once)
    started = time.monotonic()
    running.start()
    running.join(20)
    assert not running.is_alive() and time.monotonic() - started < 20
    assert store.get_scan(scan_id)["state"] == "stopped"
    assert [f["stage"] for f in store.list_scan_files(scan_id)] == ["not_scanned", "not_scanned"]


# PRD S2, S3; web K2: a pause waits for the file in hand to finish, superseding the cut-off
# of ui eng D16, and the worker keeps its lease meanwhile.
def test_pause_finishes_the_file_in_hand_and_resume_scans_the_rest(env):
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    worker = make_worker(store, storage, child_target=slow_then_extract_child)
    running = threading.Thread(target=worker.run_once)
    running.start()
    time.sleep(1.5)  # the first file's child is still in its three-second wait
    assert store.request_control(scan_id, "pause") == "pausing"
    running.join(60)
    assert store.get_scan(scan_id)["state"] == "paused"
    first, second = store.list_scan_files(scan_id)
    assert (first["stage"], second["stage"]) == ("done", "queued")
    assert [o["entity"] for o in store.list_occurrences(first["id"])] == ["EMAIL"]  # kept

    assert store.request_control(scan_id, "resume") == "queued"
    make_worker(store, storage).run_once()
    assert store.get_scan(scan_id)["state"] == "completed"
    assert [f["stage"] for f in store.list_scan_files(scan_id)] == ["done", "done"]


# PRD S4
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


# web K2, K3 (review of PR #9): the in-flight states' transitions. A worker holds the scan;
# pausing and stopping wait for it, and a second Stop of a stopping scan changes nothing.
def test_in_flight_control_transitions(env):
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    store.claim_next_scan({}, 60_000)
    with pytest.raises(StoreError):
        store.request_control(scan_id, "resume")  # running
    assert store.request_control(scan_id, "pause") == "pausing"
    for action in ("pause", "resume"):
        with pytest.raises(StoreError):
            store.request_control(scan_id, action)  # pausing
    assert store.request_control(scan_id, "stop", "alex") == "stopping"  # stop wins over pause
    assert store.scan_control(scan_id) == "stop"
    events = len(store.scan_events(scan_id))
    assert store.request_control(scan_id, "stop", "alex") == "stopping"  # a no-op, not a 409
    assert len(store.scan_events(scan_id)) == events  # and not recorded twice
    for action in ("pause", "resume"):
        with pytest.raises(StoreError):
            store.request_control(scan_id, action)  # stopping
    with pytest.raises(StoreError) as error:
        store.begin_delete(scan_id, 60_000)  # files stay while it is in flight
    assert error.value.code == "scan_busy"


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


# PRD C3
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


# gap T37: the merge step drops a model finding for a rule finding only when the scan
# keeps the rule finding's data type.
def test_a_selected_type_only_the_model_found_is_kept(env):
    from pii_app.schema import Detection

    store, storage = env
    text = "Driving licence: DL-2112-650649\n"

    class LicenceModel:
        name = "fake-model/1"

        def detect(self, segment):
            start = segment.text.find("DL-")  # the fake's own input, not a model's output
            return [] if start < 0 else [Detection(
                segment_id=segment.id, start=start, end=start + 14, entity="LICENSE_NUMBER",
                detector=self.name, score=0.9, validation="model_candidate")]

    def scanned(data_types):
        scan_id = store.create_draft_scan("Q3", "alex", retention_days=7)
        with storage.writer(scan_id) as writer:
            writer.write(text.encode())
        stored = writer.result
        store.add_scan_file(scan_id, UploadedFile("a.txt", ".txt", stored.size_bytes,
                                                  stored.sha256, stored.storage_key))
        store.queue_scan(scan_id, {"pack": "EVERYTHING", "data_types": data_types}, "cfg")
        worker = make_worker(store, storage)
        worker.pipeline = Pipeline(model_detector=LicenceModel(), model_revision="test")
        worker.run_once()
        return scan_id

    assert _entities(store, scanned(["LICENSE_NUMBER"])) == ["LICENSE_NUMBER"]
    assert _entities(store, scanned(["LICENSE_NUMBER", "DRIVERS_LICENSE"])) == ["DRIVERS_LICENSE"]
    assert _entities(store, scanned(None)) == ["DRIVERS_LICENSE"]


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
                 "model_candidate_below_threshold_needs_review",  # gap T23
                 "luhn_failed_review_possible_ocr", "dictionary_format_only",
                 "validation_failed_review_possible_placeholder_or_ocr"):
        assert not has_evidence(code), code


# PRD C7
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


# PRD C7 (/review of PR #8): in Strict mode a place without evidence is kept when the same
# value has evidence elsewhere in the file, in an earlier or a later batch, so every place
# of a value that will be redacted is offered; other places without evidence still go.
def test_strict_offers_every_place_of_a_value_with_evidence():
    from types import SimpleNamespace

    from pii_app.worker import StrictEvidence, keep_selected

    def finding(entity, value, validation):
        return SimpleNamespace(entity=entity, validation=validation,
                               fingerprint=SimpleNamespace(digest=value))

    strict = {"pack": "EVERYTHING", "mode": "strict"}
    evidence = StrictEvidence()
    bare_first = finding("IN_AADHAAR", "v1", "format_candidate")
    other = finding("IN_AADHAAR", "v2", "format_candidate")
    assert keep_selected([bare_first, other], strict, evidence) == []  # held for now
    labelled = finding("IN_AADHAAR", "v1", "checksum_pass_not_issuance_verified")
    later_bare = finding("IN_AADHAAR", "v1", "format_candidate")
    same_digest_other_type = finding("EMAIL", "v1", "format_candidate")
    assert keep_selected([labelled, later_bare, same_digest_other_type], strict, evidence) == [
        labelled, bare_first, later_bare]
    # Without the file's evidence, and in Balanced mode, nothing changes.
    assert keep_selected([bare_first, labelled], strict) == [labelled]
    assert keep_selected([bare_first, other], {"pack": "EVERYTHING"}, StrictEvidence()) == [
        bare_first, other]


# --- large files in batches (Wave 3, ui T11 step 3) ----------------------------------------
#
# Spawned children don't see monkeypatches, so these child targets set the
# test-sized limits themselves ("large" = over 100 KB, 20,000 characters per
# batch) and then run the real child.

def small_limits_child(conn, source, extension, settings, memory_mb):
    from pii_app import worker
    from pii_app.extract import core as extract

    extract.MAX_BYTES = worker.MAX_BYTES = 100_000
    extract.MAX_CHARS = 20_000
    worker._extract_child(conn, source, extension, settings, memory_mb)


def _email_doc(n: int) -> dict:
    return {"segments": [{"id": "s1", "text": f"Contact user{n}@example.com today.",
                          "method": "utf8", "anchor": {"path": f"txt/chars/{n * 100}-{n * 100 + 33}"}}],
            "warnings": [], "skipped": []}


def batch_then_fail_child(conn, source, extension, settings, memory_mb):
    conn.send(("batch", [_email_doc(1)]))
    conn.send(("failed", "extraction_failed"))


def steady_batches_child(conn, source, extension, settings, memory_mb):
    # The first batch goes at once, so process start-up doesn't count against the
    # limit; then 3 more 0.6 s apart: 1.8 s in total, longer than the 1 s limit,
    # but never 1 s between two batches.
    for n in range(4):
        if n:
            time.sleep(0.6)
        conn.send(("batch", [_email_doc(n)]))
    conn.send(("ok", {"removals": []}))


def _large_text() -> bytes:
    return b"".join(f"Line {i}: contact user{i}@example.com about claim {i}.\n".encode()
                    for i in range(2_500))


def _all_rows(store, table):
    with store.engine.connect() as conn:
        return conn.execute(sa.select(table)).all()


def test_large_file_is_scanned_and_saved_batch_by_batch(env):
    store, storage = env
    data = _large_text()
    assert len(data) > 100_000
    scan_id = make_scan(store, storage, [data])
    worker = make_worker(store, storage, child_target=small_limits_child)
    saved = []
    original = store.add_file_batch
    store.add_file_batch = lambda *a, **k: saved.append(original(*a, **k)) or saved[-1]
    worker.run_once()
    file = store.list_scan_files(scan_id)[0]
    assert (file["stage"], file["coverage"]) == ("done", "scanned")
    assert len(saved) > 1  # really in batches
    found = store.list_occurrences(file["id"])
    # Chunks overlap; a value found twice is one occurrence at its file position.
    assert len(found) == file["findings_count"] == 2_500
    assert {o["entity"] for o in found} == {"EMAIL"}
    assert len({(o["locus"], o["locus_start"]) for o in found}) == 2_500
    assert sum(saved) == 2_500
    assert file["removals"] == []


def _control_after_first_batch(store, scan_id, action, monkeypatch) -> list[int]:
    """Request the control right after the first batch is saved (not on a timer),
    returning the occurrence row counts seen at that moment."""
    seen: list[int] = []
    real = store.add_file_batch

    def save_then_control(*args, **kwargs):
        result = real(*args, **kwargs)
        if not seen:
            seen.append(len(_all_rows(store, store_mod.occurrences)))
            store.request_control(scan_id, action)
        return result

    monkeypatch.setattr(store, "add_file_batch", save_then_control)
    return seen


# PRD S2, S3; web K2: a pause that arrives between batches lets the file finish; its batches
# are its results, and the next file waits for Resume.
def test_a_pause_after_a_batch_lets_the_file_finish(env, monkeypatch):
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    seen = _control_after_first_batch(store, scan_id, "pause", monkeypatch)
    make_worker(store, storage).run_once()
    monkeypatch.undo()
    assert seen == [1]  # a batch was saved before the pause
    assert store.get_scan(scan_id)["state"] == "paused"
    assert [f["stage"] for f in store.list_scan_files(scan_id)] == ["done", "queued"]
    assert len(_all_rows(store, store_mod.occurrences)) == 1  # the finished file's result

    store.request_control(scan_id, "resume")
    make_worker(store, storage).run_once()
    assert [f["stage"] for f in store.list_scan_files(scan_id)] == ["done", "done"]
    assert len(_all_rows(store, store_mod.occurrences)) == 2


# PRD S4; web K3: Stop shows Stopping, lets the file in hand finish and keeps its results;
# the files after it are not scanned.
def test_a_stop_after_a_batch_keeps_the_finished_file(env, monkeypatch):
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    states: list[str] = []
    real = store.add_file_batch

    def save_then_stop(*args, **kwargs):
        result = real(*args, **kwargs)
        if not states:
            states.append(store.request_control(scan_id, "stop"))
        return result

    monkeypatch.setattr(store, "add_file_batch", save_then_stop)
    make_worker(store, storage).run_once()
    monkeypatch.undo()
    assert states == ["stopping"]
    assert store.get_scan(scan_id)["state"] == "stopped"
    assert [(f["stage"], f["coverage"]) for f in store.list_scan_files(scan_id)] == [
        ("done", "scanned"), ("not_scanned", "not_scanned")]
    assert len(_all_rows(store, store_mod.occurrences)) == 1


def test_failure_after_a_batch_is_a_failed_file_not_partial_findings(env):
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT])
    make_worker(store, storage, child_target=batch_then_fail_child).run_once()
    file = store.list_scan_files(scan_id)[0]
    assert (file["stage"], file["error_code"]) == ("failed", "extraction_failed")
    assert _all_rows(store, store_mod.occurrences) == []


def test_time_limit_is_between_batches_not_for_the_whole_file(env):
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT])
    started = time.monotonic()
    make_worker(store, storage, child_target=steady_batches_child, timeout=1).run_once()
    # gstack-timing-ok: asserts the file outlasted the limit (the point of the test)
    assert time.monotonic() - started > 1.5
    file = store.list_scan_files(scan_id)[0]
    assert (file["stage"], file["findings_count"]) == ("done", 4)


def test_rescan_in_batches_keeps_review_decisions(env):
    store, storage = env
    data = _large_text()
    scan_id = make_scan(store, storage, [data])
    make_worker(store, storage, child_target=small_limits_child).run_once()
    file = store.list_scan_files(scan_id)[0]
    first = store.list_occurrences(file["id"])[0]
    with store.engine.begin() as conn:
        conn.execute(store_mod.occurrences.update()
                     .where(store_mod.occurrences.c.id == first["id"])
                     .values(decision="keep", decided_by="alex"))
    store.requeue_scan(scan_id, {"pack": "DPDP_INDIA"}, "cfg")
    make_worker(store, storage, child_target=small_limits_child).run_once()
    again = {(o["locus"], o["locus_start"], o["entity"]): o
             for o in store.list_occurrences(file["id"])}
    carried = again[(first["locus"], first["locus_start"], first["entity"])]
    assert (carried["decision"], carried["decided_by"]) == ("keep", "alex")
    assert carried["run_id"] != first["run_id"]


# Regression: the serve loop had no exception boundary, so one failing step ended
# the worker process. Found by /review on 2026-11-14 (PR #1).
def test_serve_survives_a_failing_step(env, monkeypatch):
    import threading

    store, storage = env
    worker = make_worker(store, storage)
    stop = threading.Event()
    calls = []

    def flaky_run_once():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        stop.set()
        return False

    monkeypatch.setattr(worker, "run_once", flaky_run_once)
    worker.serve(stop, idle_seconds=0.01)  # must not raise
    assert len(calls) == 2


# Regression: a scan whose worker died stayed "running" forever: only queued scans
# were claimed, so it never finished and Delete / retention refused it (not idle).
# Found by /review on 2026-11-14 (PR #1).
def test_a_scan_left_running_by_a_dead_worker_is_recovered(env, monkeypatch):
    import time

    from pii_app import worker as worker_mod

    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    _scan, dead = store.claim_next_scan({}, 60_000)  # this worker then dies
    first = store.list_scan_files(scan_id)[0]
    store.set_file_stage(dead, first["id"], "extracting")

    # While its lease is live nobody else takes it, and no run rows pile up.
    with store.engine.connect() as conn:
        before = conn.execute(sa.select(sa.func.count()).select_from(store_mod.runs)).scalar()
    assert store.claim_next_scan({}, 60_000) is None
    with store.engine.connect() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(store_mod.runs)).scalar() \
            == before

    time.sleep(0.01)
    monkeypatch.setattr(worker_mod, "STALE_AFTER_MS", 0)  # the dead lease is now stale
    assert make_worker(store, storage).run_once() is True
    scan = store.get_scan(scan_id)
    assert scan["state"] == "completed"
    assert [f["stage"] for f in store.list_scan_files(scan_id)] == ["done", "done"]
    assert all(store.list_occurrences(f["id"]) for f in store.list_scan_files(scan_id))


def test_a_recovered_scan_still_honours_its_stop_flag(env):
    import time

    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT])
    store.claim_next_scan({}, 60_000)
    assert store.request_control(scan_id, "stop") == "stopping"  # web K3: shown, not yet done
    time.sleep(0.01)
    claimed = store.claim_next_scan({}, 0)
    assert claimed is not None and claimed[0]["id"] == scan_id
    make_worker(store, storage)._process(*claimed)
    assert store.get_scan(scan_id)["state"] == "stopped"


# State-machines review (TODOS "Smaller items"): a scan whose worker died while it
# was pausing is recovered, ends paused at the first checkpoint, and resumes to the end.
# PRD S5
def test_a_scan_left_pausing_by_a_dead_worker_ends_paused_and_resumes(env):
    import time

    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    _scan, dead = store.claim_next_scan({}, 60_000)  # this worker then dies
    store.set_file_stage(dead, store.list_scan_files(scan_id)[0]["id"], "extracting")
    assert store.request_control(scan_id, "pause") == "pausing"
    time.sleep(0.01)
    claimed = store.claim_next_scan({}, 0)
    assert claimed is not None and claimed[0]["id"] == scan_id
    make_worker(store, storage)._process(*claimed)
    assert store.get_scan(scan_id)["state"] == "paused"
    assert all(not store.list_occurrences(f["id"]) for f in store.list_scan_files(scan_id))

    assert store.request_control(scan_id, "resume") == "queued"
    assert make_worker(store, storage).run_once() is True
    assert store.get_scan(scan_id)["state"] == "completed"
    assert [f["stage"] for f in store.list_scan_files(scan_id)] == ["done", "done"]


# Regression: with the worker's catch-all and running-scan recovery, a scan whose
# processing raised the same error every time was re-claimed every ~2 min forever,
# never finishing, so Delete and retention kept refusing it. Found by the
# adversarial re-review on 2026-11-14 (PR #1 fixes).
def test_a_scan_that_keeps_killing_its_worker_ends_failed(env):
    import time

    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT])
    claimed = store.claim_next_scan({}, 60_000)  # attempt 1
    for _attempt in range(2):  # attempts 2 and 3 die the same way
        store.set_file_stage(claimed[1], store.list_scan_files(scan_id)[0]["id"], "extracting")
        time.sleep(0.01)
        claimed = store.claim_next_scan({}, 0)
        assert claimed is not None and claimed[0]["id"] == scan_id
    store.set_file_stage(claimed[1], store.list_scan_files(scan_id)[0]["id"], "extracting")
    time.sleep(0.01)
    assert store.claim_next_scan({}, 0) is None  # no fourth try
    scan = store.get_scan(scan_id)
    assert (scan["state"], scan["error_code"]) == ("failed", "scan_recovery_limit")
    [file] = store.list_scan_files(scan_id)
    assert (file["stage"], file["coverage"]) == ("not_scanned", "not_scanned")
    assert [r["code"] for r in file["coverage_reasons"]] == ["scan_recovery_limit"]


# Test gap from /review on 2026-11-14 (PR #1): the scan-path branch where detection
# raises ScanError (CLAUDE.md: a detector failure must fail explicitly, never
# become zero findings), including batches saved before the failure.
def test_a_detector_failure_fails_the_file_never_zero_findings(env, monkeypatch):
    from pii_app.schema import ScanError

    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    worker = make_worker(store, storage)
    real = worker.pipeline.scan_document_split
    calls = []

    def fails_on_the_second_file(document, *args, **kwargs):
        calls.append(1)
        if len(calls) > 1:
            raise ScanError("model_inference_failed")
        return real(document, *args, **kwargs)

    monkeypatch.setattr(worker.pipeline, "scan_document_split", fails_on_the_second_file)
    worker.run_once()
    first, second = store.list_scan_files(scan_id)
    assert (first["stage"], first["coverage"]) == ("done", "scanned")
    assert (second["stage"], second["coverage"]) == ("failed", "failed")
    assert second["error_code"] == "model_inference_failed"
    assert store.list_occurrences(second["id"]) == []  # failed, not "no findings"
    assert second["findings_count"] == 0 and store.get_scan(scan_id)["state"] == "completed"


def three_documents_child(conn, source, extension, settings, memory_mb):
    conn.send(("batch", [_email_doc(1), _email_doc(2), _email_doc(3)]))
    conn.send(("ok", {"removals": []}))


# Regression: one batch's detection refreshed nothing, so detection slower than
# STALE_AFTER_MS let another worker recover the live scan and throw the work away.
# The lease is now refreshed before each document is detected. Found by the
# adversarial re-review on 2026-11-14 (PR #1 fixes).
def test_the_lease_is_refreshed_before_each_document_is_detected(env, monkeypatch):
    store, storage = env
    make_scan(store, storage, [EMAIL_TEXT])
    worker = make_worker(store, storage, child_target=three_documents_child)
    events = []
    real_heartbeat, real_detect = store.heartbeat, worker.pipeline.scan_document_split
    monkeypatch.setattr(store, "heartbeat",
                        lambda lease: events.append("refresh") or real_heartbeat(lease))
    monkeypatch.setattr(worker.pipeline, "scan_document_split",
                        lambda *a, **k: events.append("detect") or real_detect(*a, **k))
    worker.run_once()
    detects = [i for i, e in enumerate(events) if e == "detect"]
    assert len(detects) == 3
    assert all(events[i - 1] == "refresh" for i in detects)


# "Scan the Other N Files" (TODOS.md, open product question from the UI build):
# after a stop, only the files left unscanned are scanned; the rest keep their results.
def test_rescan_of_only_the_files_a_stop_left_unscanned(env, monkeypatch):
    store, storage = env
    scan_id = store.create_draft_scan("Q3 records", "alex", retention_days=7)
    for index, extension in enumerate((".txt", ".log")):
        with storage.writer(scan_id) as writer:
            writer.write(EMAIL_TEXT)
        store.add_scan_file(scan_id, UploadedFile(
            display_name=f"file-{index}{extension}", extension=extension,
            size_bytes=writer.result.size_bytes, content_sha256=writer.result.sha256,
            storage_key=writer.result.storage_key))
    store.queue_scan(scan_id, {"pack": "DPDP_INDIA"}, "cfg")
    _control_after_first_batch(store, scan_id, "stop", monkeypatch)  # web K3: file 1 finishes
    make_worker(store, storage).run_once()
    monkeypatch.undo()
    done, left = store.list_scan_files(scan_id)
    assert (done["stage"], left["stage"]) == ("done", "not_scanned")

    store.requeue_scan(scan_id, {"pack": "DPDP_INDIA"}, "cfg", only_not_scanned=True)
    assert [f["stage"] for f in store.list_scan_files(scan_id)] == ["done", "queued"]
    make_worker(store, storage).run_once()

    assert store.get_scan(scan_id)["state"] == "completed"
    kept, scanned = store.list_scan_files(scan_id)
    assert kept["run_id"] == done["run_id"]  # not scanned again
    assert (scanned["stage"], scanned["coverage"], scanned["findings_count"]) == (
        "done", "scanned", done["findings_count"])
    assert scanned["run_id"] != done["run_id"]

    with pytest.raises(StoreError) as error:  # nothing is left unscanned now
        store.requeue_scan(scan_id, {"pack": "DPDP_INDIA"}, "cfg", only_not_scanned=True)
    assert error.value.code == "nothing_to_scan"
    assert store.get_scan(scan_id)["state"] == "completed"  # and the scan is untouched


# TODOS.md (from /review of PR #1): a CSV with a value in every short row has
# more findings than one document may hold, and failed as finding_limit_exceeded.
def test_dense_csv_over_the_finding_limit_is_scanned_not_failed(env):
    from pii_app.pipeline import MAX_FINDINGS_PER_DOCUMENT

    rows = MAX_FINDINGS_PER_DOCUMENT + 500
    data = ("email\n" + "".join(f"user{n}@example.com\n" for n in range(rows))).encode()
    store, storage = env
    scan_id = make_scan(store, storage, [data], extension=".csv")
    make_worker(store, storage).run_once()
    [file] = store.list_scan_files(scan_id)
    assert (file["stage"], file["coverage"], file["error_code"]) == ("done", "scanned", None)
    assert file["findings_count"] == rows


# TODOS.md (from /review of PR #1): the extraction child must not hold the
# storage master key (bytes(range(32)) in this fixture).
def keyless_child(conn, source, extension, settings, memory_mb):
    import pickle

    from pii_app import worker

    if bytes(range(32)) in pickle.dumps(source):
        os._exit(3)  # reported as extraction_crashed
    worker._extract_child(conn, source, extension, settings, memory_mb)


def test_extraction_child_is_not_given_the_master_key(env):
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT])
    make_worker(store, storage, child_target=keyless_child).run_once()
    [file] = store.list_scan_files(scan_id)
    assert (file["stage"], file["error_code"], file["findings_count"]) == ("done", None, 1)


def test_missing_original_fails_the_file_with_its_code(env):
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    storage.delete(store.list_scan_files(scan_id)[0]["storage_key"])
    make_worker(store, storage).run_once()
    first, second = store.list_scan_files(scan_id)
    assert (first["stage"], first["error_code"]) == ("failed", "storage_object_missing")
    assert second["stage"] == "done"  # the scan goes on


# Regression (2026-11-16 /review of PR #2, state-machines review): the attempt
# count was every stopped run the scan ever had, so a scan recovered twice, then
# finished and re-scanned, failed with scan_recovery_limit after one worker death.
def test_a_rescan_gets_its_own_recovery_attempts(env):
    import time

    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT])
    claimed = store.claim_next_scan({}, 60_000)
    for _attempt in range(2):  # two worker deaths, both recovered
        time.sleep(0.01)
        claimed = store.claim_next_scan({}, 0)
    make_worker(store, storage)._process(*claimed)  # then it finishes
    assert store.get_scan(scan_id)["state"] == "completed"

    store.requeue_scan(scan_id, {}, "cfg2")
    store.claim_next_scan({}, 60_000)  # the re-scan's worker dies once
    time.sleep(0.01)
    claimed = store.claim_next_scan({}, 0)
    assert claimed is not None and claimed[0]["id"] == scan_id  # recovered, not failed
    assert store.get_scan(scan_id)["state"] != "failed"


def test_a_skipped_run_does_not_reset_the_recovery_count(env):
    # A second worker that lost the race writes a skipped_locked run; that run did
    # no work and must not count as "ended normally" (2026-11-16 re-review).
    import time

    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT])
    claimed = store.claim_next_scan({}, 60_000)
    source_id = claimed[1].source_id
    for _attempt in range(2):
        time.sleep(0.01)
        claimed = store.claim_next_scan({}, 0)
    store.start_run(source_id, {"scan_id": scan_id}, {}, stale_after_ms=10**9)  # skipped_locked
    assert store._stopped_attempts(source_id) == 2


# PRD P8
def test_a_finished_scan_keeps_its_start_and_end_times(env):
    store, storage = env
    scan_id = make_scan(store, storage, [EMAIL_TEXT])
    assert make_worker(store, storage).run_once() is True
    scan = store.get_scan(scan_id)
    assert scan["state"] == "completed"
    assert scan["started_ms"] is not None and scan["finished_ms"] >= scan["started_ms"]
