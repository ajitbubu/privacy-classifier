"""Built-in scheduler (gap C1). Synthetic files only; the clock is the store's clock."""

import json
import logging
import os
import secrets
import signal
import subprocess
import sys
import threading

import pytest

from pii_app.audit.keys import load_keyring
from pii_app.jobs.jobs import Job, JobConfigError, RunnerConfig, run_job
from pii_app.jobs.scheduler import MAX_WAIT_SECONDS, Scheduler
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store, StoreError

MINUTE = 60_000


def make_job(root, name="share", interval=15):
    return Job.model_validate({"version": 1, "name": name, "interval_minutes": interval,
                               "source": {"kind": "fs", "root": str(root)}})


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "share"
    root.mkdir()
    (root / "a.txt").write_text("contact asha@example.com")
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    now = [1_000 * MINUTE]
    store = Store(url, clock=lambda: now[0])
    keyring = load_keyring(str(ring))
    calls = []

    def run_one(job, started_by=None):
        calls.append(job.name)
        return run_job(job, store=store, pipeline=Pipeline(), keyring=keyring,
                       settings=Settings(provider="none", ocr=False),
                       config=RunnerConfig(60, 120, 300), started_by=started_by)

    yield {"root": root, "store": store, "now": now, "calls": calls, "run_one": run_one,
           "url": url, "ring": ring, "tmp": tmp_path}
    store.close()


def test_jobs_need_an_interval_and_unique_names(env):
    without = Job.model_validate({"version": 1, "name": "x",
                                  "source": {"kind": "fs", "root": str(env["root"])}})
    with pytest.raises(JobConfigError) as error:
        Scheduler([without], env["store"], env["run_one"])
    assert (error.value.code, error.value.fields) == ("job_interval_missing", ["x"])
    with pytest.raises(JobConfigError) as error:
        Scheduler([make_job(env["root"]), make_job(env["root"])], env["store"], env["run_one"])
    assert error.value.code == "job_name_duplicate"


def test_runs_when_due_and_not_before(env):
    scheduler = Scheduler([make_job(env["root"])], env["store"], env["run_one"])
    assert scheduler.run_pending() == 1  # never run -> due now
    assert scheduler.run_pending() == 0
    env["now"][0] += 14 * MINUTE
    assert scheduler.run_pending() == 0
    env["now"][0] += 1 * MINUTE
    assert scheduler.run_pending() == 1
    assert env["store"].count_runs(scheduler.source_ids["share"], ("completed",)) == 2


def test_restart_uses_the_store_not_memory(env):
    Scheduler([make_job(env["root"])], env["store"], env["run_one"]).run_pending()
    env["now"][0] += 5 * MINUTE
    restarted = Scheduler([make_job(env["root"])], env["store"], env["run_one"])
    assert restarted.run_pending() == 0  # a manual or earlier run counts too
    env["now"][0] += 10 * MINUTE
    assert restarted.run_pending() == 1


def test_most_overdue_job_runs_first(env):
    jobs = [make_job(env["root"], "fast", 5), make_job(env["root"], "slow", 60)]
    scheduler = Scheduler(jobs, env["store"], env["run_one"])
    scheduler.run_pending()
    env["now"][0] += 61 * MINUTE  # fast overdue by 56, slow by 1
    env["calls"].clear()
    scheduler.run_pending()
    assert env["calls"] == ["fast", "slow"]


def test_crashing_job_is_logged_without_message_and_others_still_run(env, caplog):
    def run_one(job):
        if job.name == "bad":
            raise RuntimeError("asha@example.com leaked")
        return env["run_one"](job)

    outcomes = []
    jobs = [make_job(env["root"], "bad"), make_job(env["root"], "good")]
    scheduler = Scheduler(jobs, env["store"], run_one,
                          on_outcome=lambda job, out: outcomes.append((job.name, out)))
    with caplog.at_level(logging.ERROR):
        assert scheduler.run_pending() == 2
    assert outcomes[0] == ("bad", None) and outcomes[1][1].status == "completed"
    assert "asha" not in caplog.text
    assert any(getattr(r, "error_type", "") == "RuntimeError" for r in caplog.records)
    # The crash recorded no run, but it must not retry in a tight loop.
    assert scheduler.run_pending() == 0


def test_store_errors_stop_the_scheduler(env):
    def run_one(job):
        raise StoreError("store_unavailable")

    with pytest.raises(StoreError):
        Scheduler([make_job(env["root"])], env["store"], run_one).run_pending()


def test_wait_is_bounded_and_stop_ends_serve(env):
    stop = threading.Event()
    scheduler = Scheduler([make_job(env["root"], interval=600)], env["store"], env["run_one"],
                          on_outcome=lambda job, out: stop.set())
    scheduler.serve(stop)  # runs the due job, then the outcome hook stops it
    assert env["calls"] == ["share"]
    assert scheduler.seconds_until_next() == MAX_WAIT_SECONDS


def test_cli_serve_runs_then_exits_cleanly_on_sigterm(env):
    job_file = env["tmp"] / "job.yaml"
    job_file.write_text(f"version: 1\nname: share\ninterval_minutes: 60\n"
                        f"source: {{kind: fs, root: '{env['root']}'}}\n")
    proc = subprocess.Popen(
        [sys.executable, "-m", "pii_app.cli", "serve", "--job", str(job_file)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        env={**os.environ, "PII_STORE_URL": env["url"], "PII_HMAC_KEYRING": str(env["ring"]),
             "PII_NER_PROVIDER": "none", "PII_OCR": "off"},
    )
    try:
        line = json.loads(proc.stdout.readline())
        assert (line["job"], line["status"]) == ("share", "completed")
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=30) == 0
    finally:
        proc.kill()


def test_cli_serve_rejects_job_without_interval(env):
    job_file = env["tmp"] / "job.yaml"
    job_file.write_text(f"version: 1\nname: share\nsource: {{kind: fs, root: '{env['root']}'}}\n")
    result = subprocess.run(
        [sys.executable, "-m", "pii_app.cli", "serve", "--job", str(job_file)],
        capture_output=True, text=True,
        env={**os.environ, "PII_STORE_URL": env["url"], "PII_NER_PROVIDER": "none"},
    )
    assert result.returncode == 2
    assert "job_interval_missing" in result.stderr


def test_stop_signal_cannot_deadlock_on_the_event_lock():
    """The signal can land while the main thread holds the event's lock
    (entering stop.wait()). The handler must not wait on that lock."""
    import threading

    from pii_app.cli import stop_handler

    stop = threading.Event()
    with stop._cond:  # what the main thread holds while entering wait()
        done = threading.Event()
        caller = threading.Thread(target=lambda: (stop_handler(stop)(), done.set()), daemon=True)
        caller.start()
        assert done.wait(2)  # the handler returned while the lock was held
    assert stop.wait(2)


# web W23: the scheduler records the sources its job files define, for the web UI to list
# read-only with their schedule before any run, and runs one when Scan Now asks for it.
def test_the_scheduler_records_its_sources_and_schedules(env):
    job = Job.model_validate({"version": 1, "name": "share", "interval_minutes": 15,
                              "schedule_hint": "every quarter hour", "full_rescan_every": 3,
                              "source": {"kind": "fs", "root": str(env["root"])}})
    scheduler = Scheduler([job], env["store"], env["run_one"])
    listed = env["store"].job_file_sources()
    assert list(listed) == ["share"]
    row = listed["share"]
    assert (row["kind"], row["source_id"]) == ("fs", scheduler.source_ids["share"])
    # The timing fields only: never the folder.
    assert row["schedule"] == {"interval_minutes": 15, "schedule_hint": "every quarter hour",
                               "watch": False, "full_rescan_every": 3}
    assert str(env["root"]) not in json.dumps(row)
    assert row["seen_ms"] == env["now"][0]
    env["now"][0] += MINUTE
    scheduler.run_pending()
    assert env["store"].job_file_sources()["share"]["seen_ms"] == env["now"][0]
    # A restart records them again, and a Scan Now already waiting survives it.
    assert env["store"].request_job_scan("share", "admin@example.com")
    Scheduler([job], env["store"], env["run_one"])
    assert env["store"].job_file_sources()["share"]["requested_by"] == "admin@example.com"


def test_scan_now_runs_a_job_at_once_for_whoever_asked(env):
    store = env["store"]
    scheduler = Scheduler([make_job(env["root"])], store, env["run_one"])
    assert scheduler.run_pending() == 1
    env["now"][0] += MINUTE
    assert scheduler.run_pending() == 0  # not due for 14 more minutes
    assert store.request_job_scan("share", "admin@example.com")
    assert not store.request_job_scan("missing", "admin@example.com")
    assert scheduler.run_pending() == 1  # asked for: due now
    latest = store.latest_run(scheduler.source_ids["share"])
    assert latest.started_by == "admin@example.com"  # theirs to pause or stop
    assert store.job_file_sources()["share"]["requested_ms"] is None  # once
    assert scheduler.run_pending() == 0
    events = store.source_events("share")
    assert [(e["action"], e["actor"]) for e in events] == [("scan_requested", "admin@example.com")]


def test_a_request_is_taken_once(env):
    store = env["store"]
    scheduler = Scheduler([make_job(env["root"])], store, env["run_one"])
    source_id = scheduler.source_ids["share"]
    assert store.take_job_request(source_id) == (False, None)
    store.request_job_scan("share", "admin@example.com")
    assert store.take_job_request(source_id) == (True, "admin@example.com")
    assert store.take_job_request(source_id) == (False, None)


# sap R18 (review N4): serve reports a revoked job as skipped with the code source_revoked,
# never as crashed, and stops that job's file watch.
def test_a_revoked_job_is_reported_skipped_and_its_watch_stops(env, capsys):
    from pii_app.cli import _print_outcome

    class Watcher:
        def __init__(self):
            self.stopped = 0

        def take(self):
            return set()

        def discard(self):
            pass

        def stop(self):
            self.stopped += 1

    watcher, outcomes = Watcher(), []
    job = make_job(env["root"], "watched")
    scheduler = Scheduler([job], env["store"], env["run_one"], watchers={"watched": watcher},
                          run_changes=lambda job, paths: None,
                          on_outcome=lambda job, out: outcomes.append(out))
    assert scheduler.run_pending() == 1
    assert env["store"].revoke_source("watched", "admin-person")
    env["now"][0] += 16 * MINUTE
    assert scheduler.run_pending() == 1
    skipped = outcomes[-1]
    assert (skipped.status, skipped.summary) == ("skipped", {"code": "source_revoked"})
    assert watcher.stopped == 1 and "watched" not in scheduler.watchers
    capsys.readouterr()
    _print_outcome(job, skipped)
    assert json.loads(capsys.readouterr().out) == {
        "job": "watched", "status": "skipped", "code": "source_revoked"}


# sap R18: revoking one job-file source fences that job only. Its next due run meets the
# revocation, which is logged with the code source_revoked; the other job still runs, and a
# restarted scheduler starts with the revoked job left out (it used to end serve for every job
# and refuse to start again while that job file was there).
def test_a_revoked_source_is_skipped_and_the_others_keep_running(env, caplog):
    other = env["tmp"] / "other"
    other.mkdir()
    (other / "b.txt").write_text("synthetic text")
    jobs = [make_job(env["root"], "a-revoked"), make_job(other, "b-other")]
    scheduler = Scheduler(jobs, env["store"], env["run_one"])
    assert scheduler.run_pending() == 2
    assert env["store"].revoke_source("a-revoked", "admin-person")
    env["now"][0] += 16 * MINUTE
    env["calls"].clear()
    with caplog.at_level(logging.WARNING, logger="pii_app.jobs.scheduler"):
        assert scheduler.run_pending() == 2  # a-revoked is tried first, then b-other runs
    assert env["calls"] == ["a-revoked", "b-other"]
    assert [(r.job, r.code) for r in caplog.records if r.getMessage() == "job skipped"] == [
        ("a-revoked", "source_revoked")]
    assert [job.name for job in scheduler.jobs] == ["b-other"]
    env["now"][0] += 16 * MINUTE
    env["calls"].clear()
    assert scheduler.run_pending() == 1 and env["calls"] == ["b-other"]
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="pii_app.jobs.scheduler"):
        restarted = Scheduler(jobs, env["store"], env["run_one"])
    assert [job.name for job in restarted.jobs] == ["b-other"]
    assert [(r.job, r.code) for r in caplog.records if r.getMessage() == "job skipped"] == [
        ("a-revoked", "source_revoked")]
    env["now"][0] += 16 * MINUTE
    env["calls"].clear()
    assert restarted.run_pending() == 1 and env["calls"] == ["b-other"]
    assert restarted.seconds_until_next() > 0
