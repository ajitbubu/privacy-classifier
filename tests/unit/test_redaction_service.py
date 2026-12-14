"""ui ET3 (ui eng D17, D21, D24, D26): approve-and-run redaction, per-file status,
Redact wins on overlap, latest-run downloads, streamed ZIP with fixed members.
Invented values only."""

import io
import zipfile

import pytest
import sqlalchemy as sa
from test_decisions import PHONE_AND_EMAIL
from test_worker import EMAIL_TEXT, env, make_scan, make_worker  # noqa: F401  (fixture)

from pii_app.pipeline import Pipeline
from pii_app.store import store as store_mod
from pii_app.store.storage import StorageError
from pii_app.store.store import ApprovalStale, LeaseLost, StoreError
from pii_app.transform.redact import RedactionError, merge_spans, partly_redacted
from pii_app.transform.redaction_service import RedactionService, _member_names

NONE_REMOVED = {}


def service(store, storage):
    return RedactionService(store, storage, Pipeline())


def scanned(store, storage, contents, extension=".txt"):
    scan_id = make_scan(store, storage, contents, extension)
    make_worker(store, storage).run_once()
    return scan_id


def approve(svc, store, scan_id, style="label", previewed=None):
    if previewed is None:
        previewed = store.snapshot_hashes(scan_id, style)  # what the preview showed
    return svc.approve(scan_id, "alex", style, previewed, NONE_REMOVED)


def item(start, end, decision="redact", style="label", entity="EMAIL", locus="text",
         occurrence_id="o"):
    return dict(locus=locus, locus_start=start, locus_end=end, entity=entity,
                decision=decision, style=style, occurrence_id=occurrence_id)


# --- overlap resolution (ui eng D24, D17) -------------------------------------------------


# Regression: partly_redacted compared every Keep item with every Redact item and
# Preview called it once per file over the whole list, so a "keep EMAIL" rule on a
# large CSV made each preview page quadratic. Found by /review on 2026-11-14 (PR #1).
def test_partly_redacted_matches_the_pairwise_rule():
    import random

    from pii_app.transform.redact import _overlaps

    rng = random.Random(7)
    for _round in range(200):
        items = [dict(item(start, start + rng.randint(1, 6),
                           decision=rng.choice(["keep", "redact"]),
                           locus=rng.choice(["text", "txt/chars", "csv/row/2/col/email"]),
                           occurrence_id=f"o{i}"),
                      scan_file_id=rng.choice(["f1", "f2"]))
                 for i, start in enumerate(rng.randint(0, 40) for _ in range(rng.randint(0, 25)))]
        redacts = [i for i in items if i["decision"] == "redact"]
        expected = {k["occurrence_id"] for k in items
                    if k["decision"] == "keep" and any(_overlaps(k, r) for r in redacts)}
        assert partly_redacted(items) == expected


def test_overlapping_redacts_merge_with_the_strictest_style():
    spans = merge_spans([item(0, 10, style="partial", entity="PERSON"),
                         item(5, 20, style="blackout", entity="EMAIL", locus="txt/chars"),
                         item(30, 35, style="asterisks")])
    assert [(s.locus, s.start, s.end, s.style, s.entity) for s in spans] == [
        ("text", 0, 20, "blackout", "EMAIL"), ("text", 30, 35, "asterisks", "EMAIL")]


def test_redact_wins_over_an_overlapping_keep():
    items = [item(0, 10, decision="keep", style=None, occurrence_id="k1"),
             item(8, 12, occurrence_id="r1"),
             item(40, 50, decision="keep", style=None, occurrence_id="k2")]
    assert [(s.start, s.end) for s in merge_spans(items)] == [(8, 12)]
    assert partly_redacted(items) == {"k1"}


# --- running a snapshot -------------------------------------------------------------

def test_approve_and_run_redacts_and_labels_the_approval(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL])
    svc = service(store, storage)
    approve(svc, store, scan_id)
    assert svc.outputs(scan_id) is None  # nothing until the run completes
    assert svc.run_once() is True
    latest = svc.outputs(scan_id)
    assert latest["approved_by"] == "alex" and latest["approved_ms"] > 0
    [file] = latest["files"]
    assert (file["status"], file["reason_code"]) == ("verified", None)
    name, chunks = svc.open_output(scan_id, file["scan_file_id"])
    body = b"".join(chunks).decode()
    assert name == "file-0.txt"
    assert "alex.morgan" not in body and "98765" not in body
    assert "[EMAIL ADDRESS]" in body
    assert svc.run_once() is False


def test_keep_decisions_stay_and_rule_styles_apply(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL])
    store.set_type_decision(scan_id, "EMAIL", "keep", None, "Shared inbox", "alex")
    store.set_type_decision(scan_id, "PHONE", "redact", "asterisks", None, "alex")
    svc = service(store, storage)
    approve(svc, store, scan_id)
    svc.run_once()
    file = svc.outputs(scan_id)["files"][0]
    body = b"".join(svc.open_output(scan_id, file["scan_file_id"])[1]).decode()
    assert "alex.morgan@example.com" in body and "98765" not in body
    assert "Phone: " + "*" * 15 + "," in body  # the rule's style, not the default label
    with store.engine.connect() as conn:
        styles = dict(conn.execute(sa.select(store_mod.approval_items.c.decision,
                                             store_mod.approval_items.c.style)).all())
    assert styles == {"keep": None, "redact": "asterisks"}  # snapshot is exact


# PRD R6
def test_files_that_cannot_be_redacted_say_why(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [EMAIL_TEXT, EMAIL_TEXT, b"nothing here\n"])
    first, second, _third = store.list_scan_files(scan_id)
    with store.engine.begin() as conn:
        conn.execute(store_mod.scan_files.update().where(store_mod.scan_files.c.id == first["id"])
                     .values(content_sha256="0" * 64))
        conn.execute(store_mod.scan_files.update()
                     .where(store_mod.scan_files.c.id == second["id"])
                     .values(coverage="partial"))
    svc = service(store, storage)
    approve(svc, store, scan_id)
    svc.run_once()
    results = [(f["status"], f["reason_code"]) for f in svc.outputs(scan_id)["files"]]
    assert results == [("failed", "source_changed"),
                       ("not_redacted", "file_not_fully_scanned"),
                       ("verified", "nothing_to_redact")]


def test_formats_without_a_writer_are_not_redacted(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [EMAIL_TEXT], extension=".yaml")
    svc = service(store, storage)
    approve(svc, store, scan_id)
    svc.run_once()
    file = svc.outputs(scan_id)["files"][0]
    assert (file["status"], file["reason_code"], file["output_key"]) == (
        "not_redacted", "format_not_supported", None)


def test_files_over_the_redaction_size_are_not_redacted_and_say_so(env, monkeypatch):  # noqa: F811
    from pii_app.transform import redaction_service

    store, storage = env  # JSON has no streaming writer: over the size it isn't redacted
    scan_id = scanned(store, storage, [b'{"email": "alex.morgan@example.com"}'],
                      extension=".json")
    monkeypatch.setattr(redaction_service, "MAX_REDACT_BYTES", 10)
    svc = service(store, storage)
    approve(svc, store, scan_id)
    svc.run_once()
    file = svc.outputs(scan_id)["files"][0]
    assert (file["status"], file["reason_code"], file["output_key"]) == (
        "not_redacted", "file_too_large_to_redact", None)


# --- approval rules -----------------------------------------------------------------

def test_approval_preconditions(env):  # noqa: F811
    store, storage = env
    svc = service(store, storage)
    draft = store.create_draft_scan("draft", "alex", retention_days=7)
    with pytest.raises(StoreError) as error:
        approve(svc, store, draft)
    assert error.value.code == "invalid_transition"  # scan not finished

    scan_id = scanned(store, storage, [EMAIL_TEXT])
    with pytest.raises(RedactionError):
        approve(svc, store, scan_id, style="sparkle")
    approve(svc, store, scan_id)
    with pytest.raises(StoreError) as error:
        approve(svc, store, scan_id)  # the first run has not finished
    assert error.value.code == "redaction_in_progress"


def _stale(svc, store, scan_id, previewed, style="label"):
    with pytest.raises(ApprovalStale) as error:
        approve(svc, store, scan_id, style=style, previewed=previewed)
    return error.value.dimensions


def test_stale_check_names_each_changed_dimension(env):  # noqa: F811
    store, storage = env
    svc = service(store, storage)
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL])
    seen = store.snapshot_hashes(scan_id, "label")

    assert _stale(svc, store, scan_id, seen, style="blackout") == ["style"]
    store.set_type_decision(scan_id, "PHONE", "keep", None, "Helpline", "alex")
    assert _stale(svc, store, scan_id, seen) == ["style"]  # a decision changed
    seen = store.snapshot_hashes(scan_id, "label")

    with store.engine.begin() as conn:
        conn.execute(store_mod.scans.update().where(store_mod.scans.c.id == scan_id)
                     .values(config_hash="other"))
    assert _stale(svc, store, scan_id, seen) == ["config"]
    seen = store.snapshot_hashes(scan_id, "label")

    store.requeue_scan(scan_id, {"pack": "GDPR"}, "other")
    make_worker(store, storage).run_once()  # same findings, new occurrence rows
    assert _stale(svc, store, scan_id, seen) == ["occurrences", "style"]
    seen = store.snapshot_hashes(scan_id, "label")

    with store.engine.begin() as conn:
        conn.execute(store_mod.scan_files.update().values(content_sha256="f" * 64))
    assert _stale(svc, store, scan_id, seen) == ["sources"]
    with store.engine.connect() as conn:
        assert conn.execute(sa.select(store_mod.approvals)).first() is None  # nothing stored

    approve(svc, store, scan_id)  # previewed again: accepted
    with store.engine.connect() as conn:
        items = conn.execute(sa.select(store_mod.approval_items.c.decision,
                                       store_mod.approval_items.c.reason)).all()
    assert sorted(items) == [("keep", "Helpline"), ("redact", None)]


def test_new_approval_supersedes_and_deletes_old_outputs(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [EMAIL_TEXT])
    svc = service(store, storage)
    approve(svc, store, scan_id, style="label")
    svc.run_once()
    old_key = svc.outputs(scan_id)["files"][0]["output_key"]

    approve(svc, store, scan_id, style="asterisks")
    with pytest.raises(StorageError):
        storage.read_all(old_key)  # deleted at once
    assert svc.outputs(scan_id) is None  # old run superseded, new one not done
    with pytest.raises(RedactionError):
        svc.stream_zip(scan_id)
    svc.run_once()
    file = svc.outputs(scan_id)["files"][0]
    body = b"".join(svc.open_output(scan_id, file["scan_file_id"])[1]).decode()
    assert "[EMAIL ADDRESS]" not in body and "*****" in body


def test_a_lost_claim_cannot_record(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [EMAIL_TEXT])
    approve(service(store, storage), store, scan_id)
    run, first = store.claim_redaction_run(stale_after_ms=60_000)
    assert store.claim_redaction_run(stale_after_ms=60_000) is None  # still fresh
    _run, second = store.claim_redaction_run(stale_after_ms=-1)  # treated as stale
    assert second == first + 1
    file_id = store.list_scan_files(scan_id)[0]["id"]
    with pytest.raises(LeaseLost):
        store.record_redaction_file(run["id"], first, file_id, "verified", None, None)
    store.record_redaction_file(run["id"], second, file_id, "verified", None, None)


# --- downloads ----------------------------------------------------------------------

def test_zip_streams_every_redacted_file(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [EMAIL_TEXT, PHONE_AND_EMAIL])
    svc = service(store, storage)
    approve(svc, store, scan_id)
    svc.run_once()
    archive = zipfile.ZipFile(io.BytesIO(b"".join(svc.stream_zip(scan_id))))
    assert archive.namelist() == ["file-0.txt", "file-1.txt"]
    for name in archive.namelist():
        assert b"alex.morgan" not in archive.read(name)


def test_zip_members_are_fixed_and_a_deleted_member_fails_loudly(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [EMAIL_TEXT, EMAIL_TEXT])
    svc = service(store, storage)
    approve(svc, store, scan_id)
    svc.run_once()
    stream = svc.stream_zip(scan_id)
    next(stream)  # download under way
    approve(svc, store, scan_id)  # supersedes: outputs deleted
    with pytest.raises(StorageError):
        b"".join(stream)


def test_member_names_are_flat_and_unique():
    files = [{"display_name": n} for n in ("a.txt", "../x/a.txt", "b", "b", " ")]
    assert _member_names(files) == ["a.txt", "a (2).txt", "b", "b (2)", "file"]


# web W110: a HEIC/HEIF photo's copy is a JPEG, and is named for it
def test_a_photo_written_as_another_type_is_named_for_it():
    from pii_app.transform.redact_image import copy_extension, copy_name

    files = [{"display_name": n} for n in ("IMG_1.heic", "IMG_1.HEIF", "IMG_1.jpg", "a.png")]
    assert _member_names(files) == ["IMG_1.jpg", "IMG_1 (2).jpg", "IMG_1 (3).jpg", "a.png"]
    assert [copy_name(n) for n in ("x.heic", "heic", ".heic", "v1.heic/notes")] == [
        "x.jpg", "heic", ".heic", "v1.heic/notes"]
    assert (copy_extension(".heic"), copy_extension(".png")) == (".jpg", ".png")


def test_partly_scanned_email_is_redacted_when_only_attachments_were_skipped(env):  # noqa: F811
    from test_redact import EML_DOC

    store, storage = env
    scan_id = scanned(store, storage, [EML_DOC], extension=".eml")
    [file] = store.list_scan_files(scan_id)
    assert file["coverage"] == "partial"  # the PDF attachment wasn't scanned
    assert file["removals"][2] == "1 attachment that can't be redacted yet (PDF)"
    svc = service(store, storage)
    approve(svc, store, scan_id)
    svc.run_once()
    [result] = svc.outputs(scan_id)["files"]
    assert (result["status"], result["reason_code"]) == ("verified", None)
    body = b"".join(svc.open_output(scan_id, result["scan_file_id"])[1]).decode()
    assert "alex.morgan" not in body and "scan.pdf" not in body


# Regression (/review of PR #8): an attachment that was not scanned but that the email
# writer would copy (it has a writer) left the file redactable, with that part unread.
def test_an_unscanned_attachment_the_writer_would_copy_keeps_the_email_unredacted(env):  # noqa: F811
    from email.message import EmailMessage

    message = EmailMessage()
    message["From"] = "alex.morgan@example.com"
    message.set_content("See the notes.\n")
    message.add_attachment(b"notes\n", maintype="text", subtype="plain", filename="notes.txt")
    store, storage = env
    scan_id = scanned(store, storage, [message.as_bytes()], extension=".eml")
    [file] = store.list_scan_files(scan_id)
    with store.engine.begin() as conn:  # as if the attachment had failed to extract
        conn.execute(store_mod.scan_files.update().where(store_mod.scan_files.c.id == file["id"])
                     .values(coverage="partial", coverage_reasons=[
                         {"code": "attachment_failed", "locus": "eml/attachment/1",
                          "detail": "document_parse_failed"}]))
    svc = service(store, storage)
    approve(svc, store, scan_id)
    svc.run_once()
    [result] = svc.outputs(scan_id)["files"]
    assert (result["status"], result["reason_code"]) == ("not_redacted", "file_not_fully_scanned")


def test_partly_scanned_files_of_other_kinds_stay_unredacted(env):  # noqa: F811
    from pii_app.transform.redaction_service import strips_unscanned

    page = {"code": "page_without_text_ocr_off", "locus": "pdf/page/2", "detail": None}
    attachment = {"code": "attachment_type_not_scanned", "locus": "eml/attachment/2", "detail": None}
    assert not strips_unscanned({"coverage": "partial", "extension": ".pdf", "coverage_reasons": [page]})
    assert not strips_unscanned({"coverage": "partial", "extension": ".eml",
                                 "coverage_reasons": [attachment, {**page, "locus": "eml/body/1"}]})
    assert strips_unscanned({"coverage": "partial", "extension": ".eml", "coverage_reasons": [attachment]})


# Child targets must be module-level so the spawned process can import them.
def crashing_redaction(conn, data, extension, spans, memory_mb, *_expected):
    import os

    os._exit(3)


def slow_redaction(conn, data, extension, spans, memory_mb, *_expected):
    import time

    time.sleep(60)


@pytest.mark.parametrize(("child", "code"), [(crashing_redaction, "redaction_crashed"),
                                             (slow_redaction, "redaction_time_limit")])
def test_redaction_runs_in_a_limited_child(env, child, code):  # noqa: F811
    from pii_app.settings import Settings

    store, storage = env
    scan_id = scanned(store, storage, [EMAIL_TEXT])
    svc = RedactionService(store, storage, Pipeline(), child_target=child,
                           settings=Settings(provider="none", ocr=False, file_timeout_seconds=1))
    approve(svc, store, scan_id)
    svc.run_once()
    [file] = svc.outputs(scan_id)["files"]
    assert (file["status"], file["reason_code"], file["output_key"]) == ("failed", code, None)


# --- large TXT/LOG: streamed redaction (Wave 3, ui T11 step 4b) -----------------------------
#
# MAX_REDACT_BYTES is lowered in the parent so ordinary files take the large
# path; the child streams whatever it is given.

def _all_outputs(service_, scan_id):
    latest = service_.outputs(scan_id)
    out = {}
    for file in latest["files"]:
        if file["status"] == "verified":
            _name, chunks = service_.open_output(scan_id, file["scan_file_id"])
            out[file["scan_file_id"]] = b"".join(chunks)
    return latest, out


def _stored_keys(storage):
    return {p.name for p in storage.root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("extension", [".txt", ".log"])
def test_large_text_redaction_matches_the_in_memory_writer(env, monkeypatch, extension):  # noqa: F811
    from pii_app.transform import redaction_service

    store, storage = env
    body = "\ufeff" + "Ünïcode line — call +91 98765 43210.\n" + PHONE_AND_EMAIL.decode() * 3
    scan_id = scanned(store, storage, [body.encode()], extension=extension)
    svc = service(store, storage)
    approve(svc, store, scan_id)
    svc.run_once()
    small_latest, small = _all_outputs(svc, scan_id)

    monkeypatch.setattr(redaction_service, "MAX_REDACT_BYTES", 10)
    approve(svc, store, scan_id)
    svc.run_once()
    large_latest, large = _all_outputs(svc, scan_id)
    assert [f["status"] for f in large_latest["files"]] == ["verified"]
    assert list(large.values()) == list(small.values())  # byte-identical copy
    assert b"98765" not in next(iter(large.values()))


def test_large_csv_redaction_matches_the_in_memory_writer(env, monkeypatch):  # noqa: F811
    from pii_app.transform import redaction_service

    store, storage = env
    body = ("Name,Email,Phone\r\n" + "".join(
        f'Person {i},user{i}@example.com,"+91 98765 4321{i % 10}"\r\n' for i in range(40)))
    scan_id = scanned(store, storage, [body.encode()], extension=".csv")
    svc = service(store, storage)
    approve(svc, store, scan_id)
    svc.run_once()
    _small_latest, small = _all_outputs(svc, scan_id)

    monkeypatch.setattr(redaction_service, "MAX_REDACT_BYTES", 10)
    approve(svc, store, scan_id)
    svc.run_once()
    large_latest, large = _all_outputs(svc, scan_id)
    assert [f["status"] for f in large_latest["files"]] == ["verified"]
    assert list(large.values()) == list(small.values())
    assert b"@example.com" not in next(iter(large.values()))


def keyless_large_child(conn, source, extension, spans, memory_mb):
    """The real large writer, refusing to run if it was handed the master key."""
    import os
    import pickle

    from pii_app.transform import redaction_service

    if bytes(range(32)) in pickle.dumps(source):
        os._exit(3)
    redaction_service._redact_large_child(conn, source, extension, spans, memory_mb)


def keyless_verify_child(conn, source, extension, memory_mb):
    import os
    import pickle

    from pii_app.transform import redaction_service

    if bytes(range(32)) in pickle.dumps(source):
        os._exit(3)
    redaction_service._verify_child(conn, source, extension, memory_mb)


# TODOS.md (from /review of PR #1): redaction children must not hold the master key.
def test_redaction_children_are_not_given_the_master_key(env, monkeypatch):  # noqa: F811
    from pii_app.transform import redaction_service

    store, storage = env
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL])
    monkeypatch.setattr(redaction_service, "MAX_REDACT_BYTES", 10)
    svc = RedactionService(store, storage, Pipeline(), large_child_target=keyless_large_child,
                           verify_child_target=keyless_verify_child, poll_seconds=0.05)
    approve(svc, store, scan_id)
    svc.run_once()
    [file] = svc.outputs(scan_id)["files"]
    assert (file["status"], file["reason_code"]) == ("verified", None)
    assert b"@example.com" not in storage.read_all(file["output_key"])


def large_child_leaving_a_value(conn, source, extension, spans, memory_mb):
    """Writes an output that still holds an email where it claims position 0-23
    is masked, and reports that same extraction. The parent re-extracts the
    stored bytes itself and refuses."""
    _original, output = source
    with output.writer() as out:
        out.write(b"alex.morgan@example.com\n")
    conn.send(("batch", {"placed": [("text", 0, 23, "label")]}))
    conn.send(("batch", {"documents": [{"segments": [{
        "id": "s1", "text": "alex.morgan@example.com", "method": "utf8",
        "anchor": {"path": "text"}}], "warnings": [], "skipped": []}]}))
    conn.send(("ok", {"masked": 1}))


def large_child_failing_after_output(conn, source, extension, spans, memory_mb):
    _original, output = source
    with output.writer() as out:
        out.write(b"x")
    conn.send(("batch", {"placed": []}))
    conn.send(("failed", "verification_failed"))


@pytest.mark.parametrize("child, status, code", [
    (large_child_leaving_a_value, "not_redacted", "residual_detection"),
    (large_child_failing_after_output, "not_redacted", "verification_failed"),
])
def test_large_redaction_failures_leave_no_output(env, monkeypatch, child, status, code):  # noqa: F811
    from pii_app.transform import redaction_service

    store, storage = env
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL])
    monkeypatch.setattr(redaction_service, "MAX_REDACT_BYTES", 10)
    before = _stored_keys(storage)
    svc = RedactionService(store, storage, Pipeline(), large_child_target=child,
                           poll_seconds=0.05)
    approve(svc, store, scan_id)
    svc.run_once()
    file = svc.outputs(scan_id)["files"][0]
    assert (file["status"], file["reason_code"], file["output_key"]) == (status, code, None)
    assert _stored_keys(storage) == before  # the written output was deleted


# Regression: a detector ScanError during the re-scan escaped run_once and ended
# the worker; the run was then re-claimed and crashed again. Found by /review on
# 2026-11-14 (PR #1).
@pytest.mark.parametrize("large", [False, True])
def test_detector_failure_during_rescan_fails_the_file_not_the_worker(env, monkeypatch,  # noqa: F811
                                                                     large):
    from pii_app.schema import ScanError
    from pii_app.transform import redaction_service

    store, storage = env
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL])
    if large:
        monkeypatch.setattr(redaction_service, "MAX_REDACT_BYTES", 10)
    before = _stored_keys(storage)
    svc = RedactionService(store, storage, Pipeline(), poll_seconds=0.05)
    approve(svc, store, scan_id)

    class FailingDetector:
        name = "model/failing"

        def detect(self, segment):
            raise ScanError("model_inference_failed")

    svc.pipeline.detectors.append(FailingDetector())
    assert svc.run_once() is True  # must not raise
    file = svc.outputs(scan_id)["files"][0]
    assert (file["status"], file["reason_code"], file["output_key"]) == (
        "failed", "verification_detector_failed", None)
    assert _stored_keys(storage) == before  # nothing written stays


def test_large_redaction_refuses_a_changed_original(env, monkeypatch):  # noqa: F811
    from pii_app.transform import redaction_service

    store, storage = env
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL])
    monkeypatch.setattr(redaction_service, "MAX_REDACT_BYTES", 10)
    with store.engine.begin() as conn:
        conn.execute(store_mod.scan_files.update().values(content_sha256="0" * 64))
    svc = service(store, storage)
    approve(svc, store, scan_id)
    svc.run_once()
    file = svc.outputs(scan_id)["files"][0]
    assert (file["status"], file["reason_code"]) == ("failed", "source_changed")


# Test gap from /review on 2026-11-14 (PR #1): per-finding Keep/Redact decisions
# through approve, the stale check and a superseding approval (only type rules and
# defaults were covered).
def test_per_finding_decisions_through_approve_stale_and_supersede(env):  # noqa: F811
    store, storage = env
    scan_id = scanned(store, storage, [PHONE_AND_EMAIL])
    rows = {r["entity"]: r for r in store.resolve_decisions(scan_id)}
    store.set_occurrence_decision(rows["EMAIL"]["occurrence_id"], "redact", "blackout", None, "alex")
    store.set_occurrence_decision(rows["PHONE"]["occurrence_id"], "keep", None, "Helpline", "alex")
    svc = service(store, storage)

    seen = store.snapshot_hashes(scan_id, "label")
    store.set_occurrence_decision(rows["PHONE"]["occurrence_id"], "redact", None, None, "alex")
    assert _stale(svc, store, scan_id, seen) == ["style"]  # a finding's decision changed
    store.set_occurrence_decision(rows["PHONE"]["occurrence_id"], "keep", None, "Helpline", "alex")

    approve(svc, store, scan_id)
    with store.engine.connect() as conn:
        items = {(r.decision, r.style, r.reason, r.provenance) for r in conn.execute(
            sa.select(store_mod.approval_items)).all()}
    assert items == {("redact", "blackout", None, "occurrence"),
                     ("keep", None, "Helpline", "occurrence")}
    svc.run_once()
    [first] = svc.outputs(scan_id)["files"]
    output = storage.read_all(first["output_key"])
    assert b"alex.morgan" not in output and b"98765" in output  # Keep left the phone

    approve(svc, store, scan_id, style="asterisks")  # supersedes: per-finding choices hold
    svc.run_once()
    [second] = svc.outputs(scan_id)["files"]
    with pytest.raises(StorageError):
        storage.read_all(first["output_key"])
    again = storage.read_all(second["output_key"])
    assert b"alex.morgan" not in again and b"98765" in again



def small_child_reporting_a_clean_copy(conn, data, extension, spans, memory_mb, *_expected):
    """A buggy or compromised writer: returns the original unchanged but claims
    the email is masked, and reports a clean extraction."""
    from pii_app.transform.redact import Redacted

    start = data.index(b"alex.morgan")
    conn.send(("ok", {"redacted": Redacted(data=data, masked=1, removals=[],
                                           placed=[("text", start, start + 23, "label")]),
                      "documents": [{"segments": [{"id": "s1", "text": "clean", "method": "utf8",
                                                   "anchor": {"path": "text"}}],
                                     "warnings": [], "skipped": []}]}))


def large_child_reporting_a_clean_copy(conn, source, extension, spans, memory_mb):
    """Large-path twin: writes an output that still holds the email, reports a
    clean extraction of it."""
    _original, output = source
    with output.writer() as out:
        out.write(b"call alex.morgan@example.com today\n")
    conn.send(("batch", {"placed": [("text", 5, 28, "label")]}))
    conn.send(("batch", {"documents": [{"segments": [{
        "id": "s1", "text": "clean", "method": "utf8", "anchor": {"path": "text"}}],
        "warnings": [], "skipped": []}]}))
    conn.send(("ok", {"masked": 1}))


# Regression: a copy was marked verified after re-scanning the extraction the
# redaction child *reported*, not the bytes actually stored; a buggy or
# compromised writer could store a leaking copy marked verified. A fresh child now
# re-extracts the stored copy. Decided 2026-11-14 (PR #1 review).
# PRD R7
@pytest.mark.parametrize("large", [False, True])
def test_the_stored_copy_is_re_extracted_before_it_is_verified(env, monkeypatch, large):  # noqa: F811
    from pii_app.transform import redaction_service

    store, storage = env
    scan_id = scanned(store, storage, [b"Contact alex.morgan@example.com today\n"])
    before = _stored_keys(storage)
    if large:
        monkeypatch.setattr(redaction_service, "MAX_REDACT_BYTES", 10)
        svc = RedactionService(store, storage, Pipeline(), poll_seconds=0.05,
                               large_child_target=large_child_reporting_a_clean_copy)
    else:
        svc = RedactionService(store, storage, Pipeline(), poll_seconds=0.05,
                               child_target=small_child_reporting_a_clean_copy)
    approve(svc, store, scan_id)
    svc.run_once()
    file = svc.outputs(scan_id)["files"][0]
    assert (file["status"], file["reason_code"], file["output_key"]) == (
        "not_redacted", "residual_detection", None)
    # web W14 (PRD R7): what remained, by data type and place, never the value
    assert file["residuals"] == [{"code": "residual_detection", "entity": "EMAIL", "locus": "text",
                                  "count": 1}]
    assert "alex" not in str(file["residuals"])
    assert _stored_keys(storage) == before  # the leaking copy was deleted


def small_child_leaving_an_unreported_value(conn, data, extension, spans, memory_mb, *_expected):
    """A buggy or compromised writer: masks nothing and reports no position, so the email
    sits outside every reported mask, where a value the reviewer kept would be."""
    from pii_app.transform.redact import Redacted

    conn.send(("ok", {"redacted": Redacted(data=data, masked=len(spans), removals=[],
                                           placed=[])}))


def large_child_leaving_an_unreported_value(conn, source, extension, spans, memory_mb):
    original, output = source
    with original.open_reader() as reader, output.writer() as out:
        out.write(reader.read())
    conn.send(("batch", {"placed": []}))
    conn.send(("ok", {"masked": len(spans)}))


# gap T52a (from T39): an approved value the writer left where it reported no mask is
# found by its keyed fingerprint; a value also kept elsewhere may stay.
@pytest.mark.parametrize("large", [False, True])
def test_an_approved_value_left_at_an_unreported_position_is_refused(env, monkeypatch, large):  # noqa: F811
    from pii_app.audit.keys import KeyRing
    from pii_app.transform import redaction_service

    store, storage = env
    scan_id = scanned(store, storage, [b"Contact alex.morgan@example.com today\n"])
    before = _stored_keys(storage)
    keyring = KeyRing("k1", {"k1": b"k" * 32})  # make_worker's: the scan's digests
    if large:
        monkeypatch.setattr(redaction_service, "MAX_REDACT_BYTES", 10)
        child = {"large_child_target": large_child_leaving_an_unreported_value}
    else:
        child = {"child_target": small_child_leaving_an_unreported_value}
    svc = RedactionService(store, storage, Pipeline(), poll_seconds=0.05, keyring=keyring,
                           **child)
    approve(svc, store, scan_id)
    svc.run_once()
    file = svc.outputs(scan_id)["files"][0]
    assert (file["status"], file["reason_code"], file["output_key"]) == (
        "not_redacted", "approved_value_left", None)
    assert file["residuals"] == [{"code": "approved_value_left", "entity": "EMAIL",  # web W14
                                  "locus": "text", "count": 1}]
    assert _stored_keys(storage) == before


def test_approved_values_leave_out_values_also_kept():
    from pii_app.transform.redact import approved_values

    items = [{"entity": "EMAIL", "decision": "redact", "key_id": "k1", "value_digest": "a"},
             {"entity": "EMAIL", "decision": "redact", "key_id": "k1", "value_digest": "b"},
             {"entity": "EMAIL", "decision": "keep", "key_id": "k1", "value_digest": "b"},
             {"entity": "PHONE", "decision": "redact"}]  # no digest: nothing to compare
    assert approved_values(items) == {("EMAIL", "k1", "a")}


class _Captured(Exception):
    pass


# gap T52a (/review of PR #8): the API and the worker give the redaction step the HMAC key
# ring, without which approved_value_left cannot tell an approved value in a copy.
def test_the_api_and_the_worker_give_redaction_the_key_ring(tmp_path, monkeypatch):
    import json
    import secrets

    import pii_app.api.routes as routes
    import pii_app.worker as worker_mod
    from pii_app.settings import Settings

    seen = []

    def capture(*args, **kwargs):
        seen.append(kwargs.get("keyring"))
        raise _Captured

    ring_file = tmp_path / "ring.json"
    ring_file.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    keyring = worker_mod.load_keyring(str(ring_file))
    for module in (routes, worker_mod):
        monkeypatch.setattr(module, "RedactionService", capture)
        monkeypatch.setattr(module, "load_key", lambda path: b"\0" * 32)
        monkeypatch.setattr(module, "EncryptedStorage", lambda *a, **k: object())
    settings = Settings(provider="none", ocr=False, data_dir=str(tmp_path))
    with pytest.raises(_Captured):
        routes._build_uploads(settings, Pipeline(), object(), keyring)
    monkeypatch.setenv("PII_HMAC_KEYRING", str(ring_file))
    monkeypatch.setenv("PII_STORE_URL", f"sqlite:///{tmp_path / 'store.db'}")
    monkeypatch.setattr(worker_mod, "load_settings", lambda: settings)
    monkeypatch.setattr(worker_mod, "Store", lambda url: object())
    with pytest.raises(_Captured):
        worker_mod.main()
    assert seen[0] is keyring
    assert seen[1] is not None and seen[1].fingerprint("EMAIL", "a@example.org") == \
        keyring.fingerprint("EMAIL", "a@example.org")


# web W14 (PRD R7): every leftover is listed, not just the first; past MAX_RESIDUALS places one
# entry counts the rest, so the list is never silently cut short. A verified copy has none.
def test_every_residual_is_listed_and_the_rest_counted(monkeypatch):
    from pii_app.schema import Document
    from pii_app.transform import redact, redaction_service
    from pii_app.transform.redact import Masked

    class Found:
        def __init__(self, entity, path, start):
            self.entity, self.start, self.end, self.fingerprint = entity, start, start + 4, None
            self.anchor = type("Anchor", (), {"path": path})()

    findings = [Found("EMAIL", "csv/row/1", 0), Found("EMAIL", "csv/row/1", 10),
                Found("PHONE", "csv/row/2", 0), Found("EMAIL", "csv/row/3", 0)]
    placed = [(f.anchor.path, f.start, f.end, "label") for f in findings]
    monkeypatch.setattr(redact, "MAX_RESIDUALS", 2)
    masked = Masked(placed, collect=True)
    masked.check([Document(segments=[])], lambda _d: findings)
    assert masked.residuals == [
        {"code": "residual_detection", "entity": "EMAIL", "locus": "csv/row/1", "count": 2},
        {"code": "residual_detection", "entity": "PHONE", "locus": "csv/row/2", "count": 1}]
    file: dict = {}
    redaction_service._note_residuals(file, masked)
    assert file["residuals"][-1] == {"code": "residuals_not_listed", "entity": None, "locus": None,
                                     "count": 1}
    with pytest.raises(redact.RedactionError, match="residual_detection"):  # without collect: the first
        Masked(placed).check([Document(segments=[])], lambda _d: findings)
    clean: dict = {}
    redaction_service._note_residuals(clean, Masked([], collect=True))
    assert "residuals" not in clean
