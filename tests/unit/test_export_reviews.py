"""Reviewer decisions as verifier examples (gap T28d2; engine plan R-TRN-5): a Redact on
an unsure model finding of an upload scan is a real value, a false-positive mark on one of a
scheduled source is not; Keep and type-wide decisions are not exported. Each example is
built from the source at export time. The file holds values: new, owner-only, never under
an evaluation directory. A fake model stands in; invented values only."""

import json
import re
import stat
import sys
from pathlib import Path

import pytest
from test_worker import env, make_scan, make_worker  # noqa: F401  (fixture)

from pii_app.audit.keys import KeyRing
from pii_app.jobs.jobs import Job, RunnerConfig, run_job
from pii_app.pipeline import Pipeline
from pii_app.resolution.resolve import REVIEW
from pii_app.schema import Detection, Segment
from pii_app.settings import Settings
from pii_app.train.export_reviews import ExportError, export_reviews
from pii_app.train.verifier import load_reviews
from pii_app.transform.preview import PreviewLimits

SETTINGS = Settings(provider="none", ocr=False)
KEYRING = KeyRing("k1", {"k1": b"k" * 32})  # the worker's, in test_worker.make_worker
TEXT = "Ticket from Alex Morgan about the Order Desk refund.\nAlso cc Sam Lee.\n"


class UnsureModel:
    """Reports three names, all in the review band."""

    name = "unsure-model/1"

    def detect(self, segment: Segment) -> list[Detection]:
        return [Detection(segment_id=segment.id, start=m.start(), end=m.end(), entity="PERSON",
                          detector=self.name, score=0.45, validation=REVIEW)
                for m in re.finditer("Alex Morgan|Order Desk|Sam Lee", segment.text)]


def _model() -> Pipeline:
    return Pipeline(model_detector=UnsureModel(), model_revision="test")


def _uploaded(store, storage) -> dict[str, str]:
    scan_id = make_scan(store, storage, [TEXT.encode()])
    worker = make_worker(store, storage)
    worker.pipeline = _model()
    worker.run_once()
    [file] = store.list_scan_files(scan_id)
    return {TEXT[o["locus_start"]:o["locus_end"]]: o["id"] for o in store.list_occurrences(file["id"])}


# gap T28d2
def test_a_redact_on_an_unsure_upload_finding_is_a_real_value(env, tmp_path):  # noqa: F811
    store, storage = env
    occurrences = _uploaded(store, storage)
    assert set(occurrences) == {"Alex Morgan", "Order Desk", "Sam Lee"}
    store.set_occurrence_decision(occurrences["Alex Morgan"], "redact", None, None, "alex")
    store.set_occurrence_decision(occurrences["Order Desk"], "keep", None, "a team name", "alex")
    # Sam Lee: no decision of its own (kept by default as needs review): not exported.

    out = tmp_path / "reviews" / "reviews.jsonl"
    summary = export_reviews(out, store=store, pipeline=Pipeline(), keyring=KEYRING,
                             settings=SETTINGS, storage=storage, limits=PreviewLimits(30, 512))
    assert summary == {"examples": 1, "upload_redact": 1}
    [example] = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert example["label"] == 1 and example["entity"] == "PERSON"
    assert "[SPAN] Alex Morgan [/SPAN]" in example["text"] and example["origin"] == "upload_redact"
    assert stat.S_IMODE(out.stat().st_mode) == 0o600  # it holds values
    # train-verifier reads it as it is.
    assert load_reviews([out])[0] == [{k: example[k] for k in ("text", "label", "entity")}]

    with pytest.raises(ExportError, match="output_file_exists"):
        export_reviews(out, store=store, pipeline=Pipeline(), keyring=KEYRING,
                       settings=SETTINGS, storage=storage, limits=PreviewLimits(30, 512))
    gold = Path(__file__).resolve().parents[2] / "data" / "gold" / "reviews.jsonl"
    with pytest.raises(ExportError, match="evaluation_directory"):
        export_reviews(gold, store=store, pipeline=Pipeline(), keyring=KEYRING, settings=SETTINGS)
    assert not gold.exists()


# gap T28d2: files deleted since the scan are counted, never guessed.
def test_an_upload_whose_files_are_gone_is_skipped(env, tmp_path):  # noqa: F811
    store, storage = env
    occurrences = _uploaded(store, storage)
    store.set_occurrence_decision(occurrences["Sam Lee"], "redact", None, None, "alex")
    [scan] = store.list_scans()
    for file in store.list_scan_files(scan["id"]):
        storage.delete(file["storage_key"])
    summary = export_reviews(tmp_path / "out.jsonl", store=store, pipeline=Pipeline(),
                             keyring=KEYRING, settings=SETTINGS, storage=storage,
                             limits=PreviewLimits(30, 512))
    assert summary["examples"] == 0 and summary["skipped_source_unavailable"] == 1


def _job(root: Path) -> Job:
    return Job.model_validate({"version": 1, "name": "share", "full_rescan_every": 1000,
                               "source": {"kind": "fs", "root": str(root)}})


# gap T28d2: a false-positive mark on an unsure finding of a scheduled source is not a value.
def test_a_false_positive_mark_on_a_source_finding_is_not_a_value(tmp_path):
    from pii_app.store import store as store_mod
    from pii_app.store.store import Store

    root = tmp_path / "share"
    root.mkdir()
    (root / "ticket.txt").write_text(TEXT)
    (root / "gone.txt").write_text("Order Desk again\n")
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    try:
        job = _job(root)
        outcome = run_job(job, store=store, pipeline=_model(), keyring=KEYRING, settings=SETTINGS,
                          config=RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120,
                                              claim_ttl_seconds=300))
        assert outcome.status == "completed"
        rows = store.findings_for_source(store.source_id("share"))
        assert {r.validation for r in rows} == {REVIEW}
        # Every finding marked a false positive: three in ticket.txt, one in gone.txt.
        marked = [r for r in rows if r.entity == "PERSON"]
        ticket_rows = [r for r in marked if not r.locator.endswith("gone.txt")]
        assert len(marked) == 4
        for row in marked:
            store.suppress_finding(row.id, "a team, not a person", "alex")
        (root / "gone.txt").unlink()

        out = tmp_path / "reviews.jsonl"
        summary = export_reviews(out, store=store, pipeline=_model(), keyring=KEYRING,
                                 settings=SETTINGS, jobs=[job])
        examples = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
        assert summary["source_suppression"] == len(ticket_rows) == len(examples)
        assert summary["skipped_asset_not_listed"] == 1  # gone.txt was removed
        assert {e["label"] for e in examples} == {0}
        spans = sorted(re.search(r"\[SPAN\] (.*) \[/SPAN\]", e["text"]).group(1) for e in examples)
        assert spans == ["Alex Morgan", "Order Desk", "Sam Lee"]
    finally:
        store.close()


# gap T28d2
def test_the_command_needs_a_source_and_prints_counts_only(env, tmp_path, monkeypatch, capsys):  # noqa: F811
    from pii_app import cli

    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "export-reviews", "--out", str(tmp_path / "x")])
    with pytest.raises(SystemExit) as done:
        cli.main()
    assert done.value.code == 2 and "--uploads" in capsys.readouterr().err


def _large_share(tmp_path, monkeypatch):
    """A share with one text file past one read's limit, read in parts (gap T116): Alex Morgan
    in its first part, Sam Lee in its last."""
    from pii_app.extract import core
    from pii_app.jobs import files
    from pii_app.store import store as store_mod
    from pii_app.store.store import Store

    monkeypatch.setattr(core, "MAX_BYTES", 4_000)  # one read's limit
    monkeypatch.setattr(core, "MAX_CHARS", 1_000)  # a streamed document
    monkeypatch.setattr(files, "PART_CHARS", 3_000)  # a part
    root = tmp_path / "share"
    root.mkdir()
    filler = "".join(f"ordinary line {n} with nothing in it\n" for n in range(400))
    (root / "big.txt").write_text(f"Ticket from Alex Morgan.\n{filler}Also cc Sam Lee.\n")
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    job = _job(root)
    outcome = run_job(job, store=store, pipeline=_model(), keyring=KEYRING, settings=SETTINGS,
                      config=RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120,
                                          claim_ttl_seconds=300))
    assert outcome.status == "completed"
    [asset] = store.assets_for_source(store.source_id("share"))
    assert asset.asset_metadata["read_in_parts"] > 2  # read in parts, not whole
    rows = store.findings_for_source(store.source_id("share"))
    assert len(rows) == 2 and {r.validation for r in rows} == {REVIEW}
    for row in rows:
        store.suppress_finding(row.id, "not a person here", "alex")
    return store, job


# gap T138: a file read in parts is exported a part at a time, never skipped as too large.
def test_a_mark_in_a_file_read_in_parts_is_exported(tmp_path, monkeypatch):
    store, job = _large_share(tmp_path, monkeypatch)
    try:
        out = tmp_path / "reviews.jsonl"
        summary = export_reviews(out, store=store, pipeline=_model(), keyring=KEYRING,
                                 settings=SETTINGS, jobs=[job])
        examples = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
        assert summary["source_suppression"] == len(examples) == 2
        assert "skipped_asset_unreadable" not in summary
        spans = sorted(re.search(r"\[SPAN\] (.*) \[/SPAN\]", e["text"]).group(1) for e in examples)
        assert spans == ["Alex Morgan", "Sam Lee"]  # the first part's and the last's
        assert {e["label"] for e in examples} == {0}
    finally:
        store.close()


# gap T138: a part that fails counts what it left unread; what earlier parts gave stays.
def test_a_part_that_fails_counts_what_is_left_and_keeps_what_was_found(tmp_path, monkeypatch):
    from pii_app.jobs import files
    from pii_app.schema import ScanError

    store, job = _large_share(tmp_path, monkeypatch)
    real = files.core.extract_stream

    def breaks(*args, **kwargs):
        for n, document in enumerate(real(*args, **kwargs)):
            if n == 6:  # in the second part (the first is four documents)
                raise ScanError("extraction_failed")
            yield document

    monkeypatch.setattr(files.core, "extract_stream", breaks)
    try:
        out = tmp_path / "reviews.jsonl"
        summary = export_reviews(out, store=store, pipeline=_model(), keyring=KEYRING,
                                 settings=SETTINGS, jobs=[job])
        examples = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
        assert summary["source_suppression"] == len(examples) == 1
        assert summary["skipped_asset_unreadable"] == 1  # Sam Lee, in a part never read
        assert re.search(r"\[SPAN\] (.*) \[/SPAN\]", examples[0]["text"]).group(1) == "Alex Morgan"
    finally:
        store.close()
