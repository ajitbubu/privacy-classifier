"""Log files read from where their last read ended (gap T144; infra T9, R16: "durable file
identity and offsets ... record boundary preservation, rotation, truncation and supported
compressed archives"; F7: "rotation, truncation, decompression restart and baseline plus live
replay have no unexplained gaps"). A job of kind logs reads a folder's log files; each file's
checkpoint (identity, offset, keyed digests of its first bytes and of the bytes before the offset)
is committed with its findings, the next read starts there and carries forward what earlier reads
found; a file replaced, truncated or rotated under its name is read again from its start; a line
still being written waits; gzip archives are read whole, and a read killed part way resumes at its
last committed part. Invented values only."""

import gzip
import json
import os
import secrets
import uuid

import pytest
from pydantic import ValidationError

from pii_app.audit.keys import load_keyring
from pii_app.connectors import logs
from pii_app.connectors.logs import LogsConnector, log_name
from pii_app.extract import core
from pii_app.jobs.diff import finding_status
from pii_app.jobs.jobs import Job, JobConfigError, RunnerConfig, run_job
from pii_app.jobs.ledger import check_ledger_job
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

SETTINGS = Settings(provider="none", ocr=False)
CONFIG = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)
N = 400  # records any test writes


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "logs"
    root.mkdir()
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    keyring = load_keyring(str(ring))
    numbers = {keyring.fingerprint("EMAIL", f"person{i}@example.com").digest: i for i in range(N)}
    yield {"root": root, "store": store, "keyring": keyring, "numbers": numbers}
    store.close()


def record(i):
    return (f"2026-12-06T10:{i // 60 % 60:02d}:{i % 60:02d}Z level=info "
            f"user: person{i}@example.com msg: signed in\n").encode()


def records(a, b):
    return b"".join(record(i) for i in range(a, b))


def job(env, **source):
    return Job.model_validate({"version": 1, "name": f"l{uuid.uuid4().hex[:6]}",
                               "source": {"kind": "logs", "root": str(env["root"]), **source}})


def run(env, j):
    return run_job(j, store=env["store"], pipeline=Pipeline(), keyring=env["keyring"],
                   settings=SETTINGS, config=CONFIG)


def asset(env, j, name):
    source_id = env["store"].ensure_source(j.name, "logs")
    return next(a for a in env["store"].assets_for_source(source_id) if a.locator == name)


def current(env, j):
    """The record numbers whose email the source holds as found (current) in any of its files."""
    source_id = env["store"].ensure_source(j.name, "logs")
    by_id = {a.id: a for a in env["store"].assets_for_source(source_id)}
    return {env["numbers"][f.value_digest] for f in env["store"].findings_for_source(source_id)
            if f.entity == "EMAIL" and f.value_digest in env["numbers"]
            and finding_status(f, by_id[f.asset_id], set()) == "current"}


def statuses(env, j, name):
    a = asset(env, j, name)
    source_id = env["store"].ensure_source(j.name, "logs")
    return {env["numbers"][f.value_digest]: finding_status(f, a, set())
            for f in env["store"].findings_for_source(source_id)
            if f.asset_id == a.id and f.value_digest in env["numbers"]}


def append(path, data):
    with open(path, "ab") as handle:
        handle.write(data)


def later(env, monkeypatch):
    """The store's clock past a killed run's lease."""
    now = env["store"].clock() + 10 * 60_000
    monkeypatch.setattr(env["store"], "clock", lambda: now)


def kill_after(monkeypatch, parts):
    """The process killed right after its parts-th part's commit."""
    real, seen = Store.record_asset, []

    def killed(self, lease, record_, stored, *args, **kwargs):
        result = real(self, lease, record_, stored, *args, **kwargs)
        seen.append(record_.coverage)
        if len(seen) == parts:
            raise KeyboardInterrupt
        return result

    monkeypatch.setattr(Store, "record_asset", killed)
    return lambda: monkeypatch.setattr(Store, "record_asset", real)


# gap T144: a growing log is read from its offset; what earlier reads found stays found.
def test_a_growing_log_is_read_from_where_its_last_read_ended(env):
    log = env["root"] / "app.log"
    log.write_bytes(records(0, 100))
    j = job(env)
    assert run(env, j).status == "completed"
    first = asset(env, j, "app.log")
    assert first.coverage == "full" and first.asset_metadata["log_read_from"] == 0
    assert first.asset_metadata["log_bytes_read"] == log.stat().st_size
    assert first.asset_metadata["log_lines_read"] == 100
    assert current(env, j) == set(range(100))
    size = log.stat().st_size
    assert run(env, j).summary["assets"]["skipped_unchanged"] == 1  # unchanged: skipped, checkpoint kept
    append(log, records(100, 150))
    assert run(env, j).status == "completed"
    second = asset(env, j, "app.log")
    assert second.asset_metadata["log_read_from"] == size  # only the new lines read
    assert second.asset_metadata["log_bytes_read"] == len(records(100, 150))
    assert second.asset_metadata["log"]["offset"] == log.stat().st_size
    assert current(env, j) == set(range(150))
    assert set(statuses(env, j, "app.log").values()) == {"current"}


# gap T144: a line still being written waits for its newline; the coverage says so.
def test_a_line_still_being_written_waits_for_the_next_read(env):
    log = env["root"] / "app.log"
    log.write_bytes(records(0, 20) + record(20)[:-1])
    j = job(env)
    run(env, j)
    a = asset(env, j, "app.log")
    assert a.coverage == "partial:log_line_incomplete"
    assert a.asset_metadata["log_pending_bytes"] == len(record(20)) - 1
    assert current(env, j) == set(range(20))
    append(log, b"\n")
    run(env, j)
    assert asset(env, j, "app.log").coverage == "full"
    assert current(env, j) == set(range(21))


# gap T144: a log rotated (renamed, a new file under its name): nothing written is missed.
def test_a_rotated_log_leaves_no_gap(env):
    log = env["root"] / "app.log"
    log.write_bytes(records(0, 100))
    j = job(env)
    run(env, j)
    append(log, records(100, 120))  # written after the last read, before the rotation
    os.rename(log, env["root"] / "app.log.1")
    log.write_bytes(records(120, 150))
    run(env, j)
    assert asset(env, j, "app.log").asset_metadata["log_read_from"] == 0  # another file
    assert asset(env, j, "app.log.1").asset_metadata["log_read_from"] == 0  # a name not read yet
    assert current(env, j) == set(range(150))
    assert statuses(env, j, "app.log")[5] == "not_detected"  # no longer in app.log


# gap T144: truncated in place (copytruncate) and written again: read from its start.
@pytest.mark.parametrize("again", [(100, 230), (300, 305)])  # past the old offset, and short of it
def test_a_truncated_log_is_read_from_its_start(env, again):
    log = env["root"] / "app.log"
    log.write_bytes(records(0, 100))
    j = job(env)
    run(env, j)
    inode = log.stat().st_ino
    with open(log, "r+b") as handle:
        handle.truncate(0)
        handle.write(records(*again))
    assert log.stat().st_ino == inode  # the same file
    run(env, j)
    assert asset(env, j, "app.log").asset_metadata["log_read_from"] == 0
    assert current(env, j) == set(range(*again))
    assert statuses(env, j, "app.log")[0] == "not_detected"


# gap T144: rewritten in place between its first and last 4 KiB (the edges the checkpoint
# kept unchanged), then grown: the whole prefix's digest tells, and it is read from its start.
def test_a_log_rewritten_in_its_middle_is_read_from_its_start(env):
    log = env["root"] / "app.log"
    log.write_bytes(records(0, 200))
    j = job(env)
    run(env, j)
    middle = len(records(0, 100))
    assert 4096 < middle and middle + len(record(100)) < log.stat().st_size - 4096
    with open(log, "r+b") as handle:  # the same file, the same size: one line another's
        handle.seek(middle)
        handle.write(record(199))
    append(log, records(200, 210))
    run(env, j)
    assert asset(env, j, "app.log").asset_metadata["log_read_from"] == 0
    assert statuses(env, j, "app.log")[100] == "not_detected"
    assert current(env, j) == set(range(210)) - {100}


def test_a_checkpoint_from_before_the_prefix_digest_still_resumes(env):
    """gap T144: a checkpoint kept before the whole-prefix digest existed has the edges only:
    a log grown since still goes on from its offset."""
    log = env["root"] / "app.log"
    log.write_bytes(records(0, 100))
    j = job(env)
    run(env, j)
    held = asset(env, j, "app.log")
    metadata = dict(held.asset_metadata)
    metadata["log"] = {k: v for k, v in metadata["log"].items() if k != "prefix"}
    with env["store"].engine.begin() as conn:
        conn.execute(store_mod.assets.update().where(store_mod.assets.c.id == held.id)
                     .values(asset_metadata=metadata))
    append(log, records(100, 120))
    run(env, j)
    assert asset(env, j, "app.log").asset_metadata["log_read_from"] == len(records(0, 100))
    assert current(env, j) == set(range(120))


# gap T144: a gzip archive is read whole, its last line too; unchanged, it is skipped.
def test_a_gzip_archive_is_read_whole(env):
    (env["root"] / "app.log.2.gz").write_bytes(gzip.compress(records(0, 80) + record(80)[:-1]))
    j = job(env)
    assert run(env, j).status == "completed"
    a = asset(env, j, "app.log.2.gz")
    assert a.coverage == "full" and a.asset_metadata["log_compressed"] is True
    assert current(env, j) == set(range(81))
    assert run(env, j).summary["assets"]["skipped_unchanged"] == 1


# gap T144 (with gap T143): a read killed part way resumes at its last committed part, a plain log
# and a gzip archive alike (decompressed again up to there, those bytes not read again).
@pytest.mark.parametrize("name, packed", [("app.log", False), ("app.log.1.gz", True)])
def test_a_read_killed_part_way_resumes_at_its_last_part(env, monkeypatch, name, packed):
    monkeypatch.setattr(logs, "PART_BYTES", 2_000)
    body = records(0, 300)
    (env["root"] / name).write_bytes(gzip.compress(body) if packed else body)
    j = job(env)
    restore = kill_after(monkeypatch, 2)
    with pytest.raises(KeyboardInterrupt):
        run(env, j)
    restore()
    held = asset(env, j, name)
    assert held.coverage.startswith("reading:2/")
    offset = held.asset_metadata["log"]["offset"]
    assert 2_000 <= offset < len(body) // 2
    later(env, monkeypatch)
    assert run(env, j).status == "completed"
    done = asset(env, j, name)
    assert done.coverage == "full" and done.asset_metadata["log_read_from"] == offset
    assert done.asset_metadata["log_bytes_read"] == len(body) - offset
    assert current(env, j) == set(range(300))


# gap T144: a gzip archive past the ratio a ZIP member may expand to fails, never read.
def test_a_gzip_archive_that_expands_too_far_fails(env, monkeypatch):
    monkeypatch.setattr(logs, "MAX_RATIO", 2)
    (env["root"] / "app.log.3.gz").write_bytes(gzip.compress(records(0, 200)))
    j = job(env)
    outcome = run(env, j)
    assert outcome.summary["failures"] == {"log_ratio_limit": 1}
    assert current(env, j) == set()


# gap T144: a line longer than one read's limit fails the file, never cut.
def test_a_line_past_one_reads_limit_fails(env, monkeypatch):
    monkeypatch.setattr(logs, "PART_BYTES", 1_000)
    monkeypatch.setattr(core, "MAX_BYTES", 4_000)
    (env["root"] / "app.log").write_bytes(records(0, 5) + b"x" * 5_000 + b"\n" + records(5, 10))
    outcome = run(env, job(env))
    assert outcome.summary["failures"] == {"log_record_too_long": 1}


# gap T144: JSON lines logs, each value found with its field path.
def test_json_lines_logs_are_read_with_their_field_paths(env):
    lines = b"".join(json.dumps({"ts": i, "user": {"email": f"person{i}@example.com"}}).encode()
                     + b"\n" for i in range(30))
    log = env["root"] / "events.jsonl"
    log.write_bytes(lines[:len(lines) // 2].rsplit(b"\n", 2)[0] + b"\n")
    j = job(env)
    run(env, j)
    append(log, lines[len(log.read_bytes()):])
    run(env, j)
    assert asset(env, j, "events.jsonl").asset_metadata["log_read_from"] > 0
    assert current(env, j) == set(range(30))
    source_id = env["store"].ensure_source(j.name, "logs")
    paths = {f.structural_path for f in env["store"].findings_for_source(source_id)
             if f.entity == "EMAIL"}
    assert paths and all(path.endswith("user/email") for path in paths)


# gap T144: which names are logs; others are counted, never read.
def test_log_names_and_other_files(env):
    assert log_name("app.log") == ("app.log", False)
    assert log_name("app.log.1") == ("app.log", False)
    assert log_name("app.log.2.gz") == ("app.log", True)
    assert log_name("app.log-20261206.gz") == ("app.log", True)
    assert log_name("app.log.2026-12-06") == ("app.log", False)
    assert log_name("access_log-20261206") == ("access_log.log", False)
    assert log_name("events.jsonl.1") == ("events.jsonl", False)
    assert log_name("notes.pdf") is None and log_name("app.1") is None
    for name in ("app.log", "app.log.1", "notes.pdf", "image.png"):
        (env["root"] / name).write_bytes(records(0, 2))
    connector = LogsConnector(str(env["root"]))
    assert sorted(r.locator for r in connector.list_assets()) == ["app.log", "app.log.1"]
    assert connector.stats["skipped_unsupported"] == 2


# gap T144: a log job is not a ledger run's (offsets per file); refused by field, never dropped.
def test_a_log_job_is_refused_by_ledger_runs(env):
    j = job(env)
    with pytest.raises(JobConfigError) as refused:
        check_ledger_job(j)
    assert refused.value.code == "ledger_unsupported"
    with pytest.raises(ValidationError):
        job(env).model_validate({**j.model_dump(), "ledger": True})


# gap T144 (infra F7): grown, a line half written, rotated, compressed, grown, truncated in place:
# after every run each record written whole is held as found, none missed.
def test_a_logs_whole_life_leaves_no_gap(env):
    root, j = env["root"], job(env)
    log = root / "app.log"

    def check(upto):
        assert run(env, j).status in ("completed", "partial")
        assert current(env, j) >= set(range(upto))

    log.write_bytes(records(0, 100))
    check(100)
    append(log, records(100, 150))
    check(150)
    append(log, records(150, 170) + record(170)[:-1])
    check(170)
    append(log, b"\n" + records(171, 180))
    os.rename(log, root / "app.log.1")
    log.write_bytes(records(180, 200))
    check(200)
    (root / "app.log.1.gz").write_bytes(gzip.compress((root / "app.log.1").read_bytes()))
    os.remove(root / "app.log.1")
    append(log, records(200, 230))
    check(230)
    (root / "app.log.2").write_bytes(log.read_bytes())  # copytruncate: copied, then emptied
    with open(log, "r+b") as handle:
        handle.truncate(0)
        handle.write(records(230, 260))
    check(260)
    assert current(env, j) == set(range(260))


def kinds_job(env, files):
    return job(env, files=files)


# gap T145 (infra R16: "separate baseline backfill from live traffic and reserve capacity for both"):
# one folder as two jobs, its live files and its rotated ones; the live job reads while the
# backfill holds its own source, and a file rotated from one to the other leaves no gap.
def test_live_files_and_rotated_ones_are_two_jobs_with_no_gap(env):
    root = env["root"]
    log = root / "app.log"
    log.write_bytes(records(0, 100))
    (root / "app.log.1").write_bytes(records(100, 150))
    (root / "app.log.2.gz").write_bytes(gzip.compress(records(150, 200)))
    live, backfill = kinds_job(env, "live"), kinds_job(env, "rotated")
    assert sorted(r.locator for r in LogsConnector(str(root), files="live").list_assets()) \
        == ["app.log"]
    assert sorted(r.locator for r in LogsConnector(str(root), files="rotated").list_assets()) \
        == ["app.log.1", "app.log.2.gz"]
    store = env["store"]
    held_by_backfill = store.start_run(store.ensure_source(backfill.name, "logs"), {}, {},
                                       stale_after_ms=60_000)[1]
    assert held_by_backfill is not None  # a backfill run holds its source
    assert run(env, backfill).status == "skipped_locked"
    append(log, records(200, 220))
    assert run(env, live).status == "completed"  # live goes on meanwhile
    assert current(env, live) == set(range(0, 100)) | set(range(200, 220))
    store.finish_run(held_by_backfill, "completed", {})
    os.rename(log, root / "app.log.3")  # rotated out of the live job's files into the backfill's
    log.write_bytes(records(220, 240))
    run(env, live)
    run(env, backfill)
    assert current(env, live) | current(env, backfill) == set(range(240))
    assert current(env, backfill) == set(range(220))  # app.log.3 whole, written while live
    assert current(env, live) == set(range(220, 240))  # the new app.log


# gap T145: all files by default; another value is refused.
def test_files_defaults_to_all_and_refuses_others(env):
    assert job(env).source.files == "all"
    with pytest.raises(ValidationError):
        kinds_job(env, "some")
