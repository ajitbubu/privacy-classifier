"""ET3 (eng D17, D21, D24, D26): approve-and-run redaction, per-file status,
Redact wins on overlap, latest-run downloads, streamed ZIP with fixed members.
Invented values only."""

import io
import zipfile

import pytest
import sqlalchemy as sa
from test_decisions import PHONE_AND_EMAIL
from test_worker import EMAIL_TEXT, env, make_scan, make_worker  # noqa: F401  (fixture)

from pii_app import store as store_mod
from pii_app.pipeline import Pipeline
from pii_app.redact import RedactionError, merge_spans, partly_redacted
from pii_app.redaction_service import RedactionService, _member_names
from pii_app.storage import StorageError
from pii_app.store import ApprovalStale, LeaseLost, StoreError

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


# --- overlap resolution (D24, D17) -------------------------------------------------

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


def test_partly_scanned_files_of_other_kinds_stay_unredacted(env):  # noqa: F811
    from pii_app.redaction_service import strips_unscanned

    page = {"code": "page_without_text_ocr_off", "locus": "pdf/page/2", "detail": None}
    attachment = {"code": "attachment_type_not_scanned", "locus": "eml/attachment/2", "detail": None}
    assert not strips_unscanned({"coverage": "partial", "extension": ".pdf", "coverage_reasons": [page]})
    assert not strips_unscanned({"coverage": "partial", "extension": ".eml",
                                 "coverage_reasons": [attachment, {**page, "locus": "eml/body/1"}]})
    assert strips_unscanned({"coverage": "partial", "extension": ".eml", "coverage_reasons": [attachment]})


# Child targets must be module-level so the spawned process can import them.
def crashing_redaction(conn, data, extension, spans, memory_mb):
    import os

    os._exit(3)


def slow_redaction(conn, data, extension, spans, memory_mb):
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
