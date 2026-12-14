"""A large file read in parts by a scheduled run (gap T116; the scale plan's S6, infra T5, R8,
R9): a file past one read's limit, of a type the streaming extractor takes, is read instead of
refused, a part at a time, each committed (reading:k/n until the last); a local file in place.
Other types, and files past STREAM_MAX_BYTES, still fail with file_size_limit; a large file with
no text fails, never reads as clean. tests/integration/test_s3_connector.py and
test_sftp_connector.py cover remote files through the encrypted spool. Invented values only."""

import json
import os
import secrets
import tracemalloc
import uuid

import pytest

from pii_app.audit.keys import load_keyring
from pii_app.extract import core
from pii_app.jobs import files
from pii_app.jobs.diff import finding_status
from pii_app.jobs.jobs import Job, RunnerConfig, run_job
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

SETTINGS = Settings(provider="none", ocr=False)
CONFIG = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "share"
    root.mkdir()
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    yield {"root": root, "store": store, "keyring": load_keyring(str(ring))}
    store.close()


def people_csv(count, every=1):
    rows = ["name,email,note"]
    rows += [f"Person {n},{f'person{n}@example.com' if n % every == 0 else 'none'},"
             f"{'SSN 123-45-6789' if n % 7 == 0 else 'ordinary note text'}" for n in range(count)]
    return ("\n".join(rows) + "\n").encode()


def job(env):
    return Job.model_validate({"version": 1, "name": f"f{uuid.uuid4().hex[:6]}",
                               "source": {"kind": "fs", "root": str(env["root"])}})


def run(env, j):
    return run_job(j, store=env["store"], pipeline=Pipeline(), keyring=env["keyring"],
                   settings=SETTINGS, config=CONFIG)


def held(env, j, name):
    source_id = env["store"].ensure_source(j.name, "fs")
    asset = next(a for a in env["store"].assets_for_source(source_id) if a.locator == name)
    rows = [f for f in env["store"].findings_for_source(source_id) if f.asset_id == asset.id]
    return asset, rows


def small_limits(monkeypatch):
    monkeypatch.setattr(core, "MAX_BYTES", 4_000)  # one read's limit
    monkeypatch.setattr(core, "MAX_CHARS", 1_000)  # a streamed document
    monkeypatch.setattr(files, "PART_CHARS", 3_000)  # a part


@pytest.mark.parametrize("name, body", [
    ("people.csv", people_csv(400)),
    ("people.jsonl", b"".join(json.dumps({"name": f"Person {n}", "contact": {
        "email": f"person{n}@example.com"}}).encode() + b"\n" for n in range(400))),
])
def test_a_file_past_the_limit_is_read_in_parts_and_finds_what_one_read_finds(
        env, monkeypatch, name, body):
    (env["root"] / name).write_bytes(body)
    whole = job(env)
    assert run(env, whole).status == "completed"
    small_limits(monkeypatch)
    parted = job(env)
    outcome = run(env, parted)
    assert outcome.status == "completed" and outcome.summary["failures"] == {}
    one, found_once = held(env, whole, name)
    parts, found_in_parts = held(env, parted, name)
    key = lambda rows: {(f.structural_path, f.entity, f.value_digest) for f in rows}  # noqa: E731
    assert key(found_in_parts) == key(found_once) and found_once
    assert (parts.coverage, parts.tier) == ("full", one.tier)
    meta = parts.asset_metadata
    assert meta["read_streamed"] is True and meta["snapshot"] is False  # read in place
    assert meta["read_in_parts"] > 3
    assert outcome.summary["new_findings"] == len(key(found_in_parts))


def test_while_parts_remain_findings_are_unverified_and_the_last_retires(env, monkeypatch):
    path = env["root"] / "people.csv"
    path.write_bytes(people_csv(400))
    small_limits(monkeypatch)
    j = job(env)
    run(env, j)
    seen = []
    real = Store.record_asset

    def watch(self, lease, asset, stored, *args, **kwargs):
        result = real(self, lease, asset, stored, *args, **kwargs)
        if asset.coverage.startswith("reading:"):
            current, rows = held(env, j, "people.csv")
            seen.append({finding_status(f, current, set()) for f in rows})
        return result

    monkeypatch.setattr(Store, "record_asset", watch)
    path.write_bytes(people_csv(400, every=2))  # half the emails gone
    run(env, j)
    assert len(seen) > 3 and all(statuses == {"unverified"} for statuses in seen)
    asset, rows = held(env, j, "people.csv")
    emails = [finding_status(f, asset, set()) for f in rows if f.entity == "EMAIL"]
    assert emails.count("not_detected") == 200 and emails.count("current") == 200


def test_other_types_and_files_past_the_stream_limit_still_fail(env, monkeypatch):
    small_limits(monkeypatch)
    monkeypatch.setattr(core, "STREAM_MAX_BYTES", 20_000)
    (env["root"] / "page.html").write_bytes(b"<p>" + b"Email asha@example.com. " * 400 + b"</p>")
    (env["root"] / "huge.csv").write_bytes(people_csv(1_000))  # past 20,000 bytes
    outcome = run(env, job(env))
    assert outcome.summary["failures"] == {"file_size_limit": 2}


def test_a_large_file_with_no_text_fails_never_reads_as_clean(env, monkeypatch):
    small_limits(monkeypatch)
    (env["root"] / "blank.txt").write_bytes(b" \n" * 5_000)
    j = job(env)
    outcome = run(env, j)
    assert outcome.summary["failures"] == {"no_text_extracted": 1}
    asset, _ = held(env, j, "blank.txt")
    assert asset.coverage == "failed:no_text_extracted"


def test_a_file_past_ten_mib_is_read_in_bounded_memory(env):
    """The S6a proof with the real limits (about 80 s): a 12 MiB CSV, read a part at a time.
    Measured 2026-12-05: in parts, peak 68 MB; one read of the same file (limits raised), 368 MB."""
    if os.getenv("CI"):
        # about 9 minutes under coverage on a CI runner, most of the Python job's time limit
        pytest.skip("the 10 MiB proof runs locally, not in CI")
    rows = ["name,email,note"] + [
        f"Person {n},{f'person{n}@example.com' if n % 50 == 0 else 'none'},{'x' * 60}"
        for n in range(150_000)]
    (env["root"] / "big.csv").write_bytes(("\n".join(rows) + "\n").encode())
    del rows
    j = job(env)
    tracemalloc.start()
    try:
        outcome = run(env, j)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert outcome.status == "completed" and outcome.summary["failures"] == {}
    asset, found = held(env, j, "big.csv")
    assert asset.coverage == "full" and asset.asset_metadata["read_in_parts"] >= 10
    assert len({f.value_digest for f in found if f.entity == "EMAIL"}) == 3_000
    assert peak < 150_000_000, peak  # a part at a time, never the whole file


# gap T137 (infra T5): the doc_created clock of a file read in parts. A PDF or XLSX past one
# read's limit keeps the creation date it records, read from the file opened as the read opens
# it (in place here; the encrypted spool for a remote file); an unchanged one read before the
# date was kept is opened once more for the date only, its text never extracted.
DOC_RULES = "version: 1\nrules:\n  - name: docs-1y\n    keep_days: 365\n    clock: doc_created\n"


def big_xlsx(path, created):
    import openpyxl

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["name", "email"])
    for n in range(400):
        sheet.append([f"Person {n}", f"person{n}@example.com"])
    book.properties.created = created
    book.save(path)


def dated_job(env, tmp_path):
    rules = tmp_path / "doc-rules.yaml"
    rules.write_text(DOC_RULES)
    return Job.model_validate({"version": 1, "name": f"f{uuid.uuid4().hex[:6]}",
                               "full_rescan_every": 1000, "retention_rules_ref": str(rules),
                               "source": {"kind": "fs", "root": str(env["root"])}})


def test_a_file_read_in_parts_keeps_the_date_it_records(env, monkeypatch, tmp_path):
    from datetime import UTC, datetime

    small_limits(monkeypatch)
    big_xlsx(env["root"] / "old.xlsx", datetime(2010, 1, 1))
    j = dated_job(env, tmp_path)
    assert run(env, j).status == "completed"
    asset, rows = held(env, j, "old.xlsx")
    assert asset.asset_metadata["read_streamed"] and asset.asset_metadata["read_in_parts"] > 1
    assert asset.asset_metadata["created_ms"] == int(datetime(2010, 1, 1, tzinfo=UTC).timestamp() * 1000)
    retention = {r["rule"]: r for r in asset.asset_metadata["retention"]}
    assert retention["docs-1y"]["status"] == "exceeds"
    assert sum(1 for f in rows if f.entity == "EMAIL") == 400  # the text read whole after the date


def test_an_unchanged_file_read_in_parts_before_is_opened_for_its_date_only(
        env, monkeypatch, tmp_path):
    from datetime import datetime

    small_limits(monkeypatch)
    big_xlsx(env["root"] / "old.xlsx", datetime(2010, 1, 1))
    j = dated_job(env, tmp_path)
    monkeypatch.setattr(files, "CREATED_READERS", {})  # a read from before the date was kept
    run(env, j)
    asset, _ = held(env, j, "old.xlsx")
    assert "created_ms" not in asset.asset_metadata
    assert {r["rule"]: r for r in asset.asset_metadata["retention"]}["docs-1y"]["status"] \
        == "clock_unavailable"
    monkeypatch.undo()
    small_limits(monkeypatch)
    monkeypatch.setattr(core, "extract_stream", lambda *a, **k: pytest.fail("text extracted"))
    second = run(env, j)
    assert second.summary["assets"] == {"skipped_unchanged": 1}
    asset, _ = held(env, j, "old.xlsx")
    assert asset.asset_metadata["created_ms"] is not None
    assert {r["rule"]: r for r in asset.asset_metadata["retention"]}["docs-1y"]["status"] == "exceeds"


# gap T143: a read in parts that stopped part way (the process killed) is read again by the next
# run, though the file is unchanged; it never stays reading:k/n as if it were unchanged.
def test_a_read_killed_part_way_is_read_again_by_the_next_run(env, monkeypatch):
    path = env["root"] / "people.csv"
    path.write_bytes(people_csv(400))
    small_limits(monkeypatch)
    j = job(env)
    real = Store.record_asset
    parts = []

    def killed(self, lease, asset, stored, *args, **kwargs):
        result = real(self, lease, asset, stored, *args, **kwargs)
        parts.append(asset.coverage)
        if len(parts) == 2:
            raise KeyboardInterrupt  # the process is killed after its second part's commit
        return result

    monkeypatch.setattr(Store, "record_asset", killed)
    with pytest.raises(KeyboardInterrupt):
        run(env, j)
    asset, _ = held(env, j, "people.csv")
    assert asset.coverage.startswith("reading:2/")
    monkeypatch.setattr(Store, "record_asset", real)
    later = env["store"].clock() + 10 * 60_000  # the killed run's lease has gone stale
    monkeypatch.setattr(env["store"], "clock", lambda: later)
    outcome = run(env, j)
    assert outcome.status == "completed" and outcome.summary.get("skipped_unchanged", 0) == 0
    asset, rows = held(env, j, "people.csv")
    assert asset.coverage == "full"
    emails = [finding_status(f, asset, set()) for f in rows if f.entity == "EMAIL"]
    assert emails.count("current") == 400
