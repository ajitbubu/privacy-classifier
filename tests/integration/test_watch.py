"""Change watch (gap C2): runs that read only the files that changed, and the
watcher that names them. Synthetic files only."""

import importlib.util
import io
import json
import sys
import time

import pytest
from test_scheduler import MINUTE, env, make_job  # noqa: F401  (fixture)

from pii_app.audit.keys import load_keyring
from pii_app.connectors.fs import FsConnector
from pii_app.jobs.jobs import EXIT_OK, EXIT_PARTIAL, JobConfigError, RunnerConfig, run_job
from pii_app.jobs.report import write_csv, write_html
from pii_app.jobs.scheduler import Scheduler
from pii_app.jobs.watch import ChangeWatcher
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings

# The watcher itself needs the optional "watch" extra; changes runs do not.
needs_watchdog = pytest.mark.skipif(importlib.util.find_spec("watchdog") is None,
                                    reason='the "watch" extra is not installed')


# --- the connector: assets for named paths -------------------------------------------


def test_refs_for_follows_the_same_rules_as_a_listing(tmp_path):
    root = tmp_path / "share"
    (root / "hr").mkdir(parents=True)
    (root / "hr" / "a.txt").write_text("x")
    (root / "notes.tmp.txt").write_text("x")
    (root / "image.xyz").write_text("x")
    (tmp_path / "outside.txt").write_text("x")
    (root / "link.txt").symlink_to(tmp_path / "outside.txt")
    (root / "linked-dir").symlink_to(tmp_path)

    connector = FsConnector(str(root), exclude=["*.tmp.txt"])
    refs = connector.refs_for([
        "hr/a.txt",            # selected
        "gone.txt",            # no longer there
        "notes.tmp.txt",       # excluded by the job
        "image.xyz",           # unsupported type
        "link.txt",            # a symlink
        "linked-dir/outside.txt",  # through a symlinked folder
        "../outside.txt",      # outside the root
        "hr",                  # a folder
    ])
    assert [ref.locator for ref in refs] == ["hr/a.txt"]
    assert refs[0] == next(ref for ref in connector.list_assets() if ref.locator == "hr/a.txt")
    assert connector.stats["skipped_unsupported"] >= 1 and connector.stats["skipped_symlink"] >= 1


# --- a changes run -------------------------------------------------------------------


def changes(env, paths):  # noqa: F811
    return env["run_changes"](env["job"], set(paths))


@pytest.fixture
def watched(env):  # noqa: F811
    """test_scheduler's env, with a job, a second file and a changes runner."""
    (env["root"] / "b.txt").write_text("contact sam@example.com")
    env["job"] = make_job(env["root"])
    keyring = load_keyring(str(env["ring"]))  # the key ring the fixture's full runs use

    def run_changes(job, paths):
        return run_job(job, store=env["store"], pipeline=Pipeline(), keyring=keyring,
                       settings=Settings(provider="none", ocr=False),
                       config=RunnerConfig(60, 120, 300), only=paths)

    env["run_changes"] = run_changes
    return env


def statuses(env):  # noqa: F811
    import csv

    out = io.StringIO()
    write_csv(env["store"], env["store"].ensure_source("share", "fs"), out)
    return {(row["locator"], row["status"]) for row in csv.DictReader(io.StringIO(out.getvalue()))}


def test_a_changes_run_reads_only_the_named_files(watched):
    first = watched["run_one"](watched["job"])
    assert first.summary["new_findings"] == 2

    (watched["root"] / "a.txt").write_text("contact asha@example.com and ravi@example.com now")
    (watched["root"] / "b.txt").write_text("contact sam@example.com and kim@example.com too")
    watched["now"][0] += MINUTE
    outcome = changes(watched, ["a.txt"])

    assert (outcome.status, outcome.exit_code) == ("changes", EXIT_OK)
    assert outcome.summary["assets"] == {"scanned": 1} and outcome.summary["changed_paths"] == 1
    assert outcome.summary["new_findings"] == 1  # ravi; kim in b.txt was not read
    assert outcome.summary["full_rescan"] is False


def test_a_changes_run_never_makes_other_files_look_gone(watched):
    watched["run_one"](watched["job"])
    watched["now"][0] += MINUTE
    (watched["root"] / "a.txt").write_text("contact asha@example.com, changed")
    changes(watched, ["a.txt"])
    # b.txt was not listed by the changes run, and is still current.
    assert statuses(watched) == {("a.txt", "current"), ("b.txt", "current")}

    out = io.StringIO()
    write_html(watched["store"], watched["store"].ensure_source("share", "fs"), "share", out)
    assert "did not finish" not in out.getvalue() and "no longer listed" not in out.getvalue()


def test_a_changes_run_does_not_push_back_or_count_as_a_full_run(watched):
    scheduler = Scheduler([watched["job"]], watched["store"], watched["run_one"])
    watched["run_one"](watched["job"])
    due = scheduler.due_ms(watched["job"])
    watched["now"][0] += 5 * MINUTE
    (watched["root"] / "a.txt").write_text("contact asha@example.com, changed again")
    changes(watched, ["a.txt"])
    assert scheduler.due_ms(watched["job"]) == due
    source_id = watched["store"].ensure_source("share", "fs")
    assert watched["store"].count_runs(source_id, ("completed", "partial")) == 1


def test_an_unchanged_or_deleted_file_named_by_an_event_costs_nothing(watched):
    watched["run_one"](watched["job"])
    watched["now"][0] += MINUTE
    (watched["root"] / "b.txt").unlink()
    outcome = changes(watched, ["a.txt", "b.txt", "never-existed.txt"])
    assert outcome.summary["assets"] == {"skipped_unchanged": 1}  # a.txt; the others are not there
    assert ("b.txt", "current") in statuses(watched)  # only a full run decides it is gone


def test_a_failed_file_makes_the_changes_run_partial(watched):
    watched["run_one"](watched["job"])
    watched["now"][0] += MINUTE
    # past one read's limit and no text: read in parts (gap T116), it fails no_text_extracted
    (watched["root"] / "a.txt").write_bytes(b" \n" * (5 * 1024 * 1024 + 1))
    outcome = changes(watched, ["a.txt"])
    assert (outcome.status, outcome.exit_code) == ("changes_partial", EXIT_PARTIAL)
    assert ("a.txt", "unverified") in statuses(watched)


# --- the scheduler with a watcher ----------------------------------------------------


class FakeWatcher:
    def __init__(self):
        self.ready, self.discarded = set(), 0

    def take(self):
        ready, self.ready = self.ready, set()
        return ready

    def discard(self):
        self.discarded += 1
        self.ready = set()


def test_scheduler_runs_changes_between_full_runs(watched):
    watcher, seen = FakeWatcher(), []

    def run_changes(job, paths):
        seen.append((job.name, sorted(paths)))
        return watched["run_changes"](job, paths)

    outcomes = []
    scheduler = Scheduler([watched["job"]], watched["store"], watched["run_one"],
                          on_outcome=lambda job, out: outcomes.append(out.status),
                          watchers={"share": watcher}, run_changes=run_changes)
    assert scheduler.run_pending() == 1 and watcher.discarded == 1  # the first full run
    assert scheduler.run_changed() == 0                            # nothing changed

    watched["now"][0] += MINUTE
    (watched["root"] / "a.txt").write_text("contact asha@example.com and ravi@example.com")
    watcher.ready = {"a.txt"}
    assert scheduler.run_changed() == 1
    assert seen == [("share", ["a.txt"])] and outcomes == ["completed", "changes"]
    assert scheduler.run_pending() == 0   # not due: the changes run did not count
    assert scheduler.seconds_until_next() <= 1.0  # looks again soon while watching


def test_a_full_run_forgets_pending_changes(watched):
    watcher = FakeWatcher()
    watcher.ready = {"a.txt"}
    scheduler = Scheduler([watched["job"]], watched["store"], watched["run_one"],
                          watchers={"share": watcher}, run_changes=watched["run_changes"])
    scheduler.run_pending()          # reads every file, a.txt included
    assert scheduler.run_changed() == 0


def test_a_crashing_changes_run_is_logged_without_its_message(watched, caplog):
    watcher = FakeWatcher()
    watcher.ready = {"secret-name.txt"}

    def crash(job, paths):
        raise RuntimeError("contains secret-name.txt and asha@example.com")

    outcomes = []
    scheduler = Scheduler([watched["job"]], watched["store"], watched["run_one"],
                          on_outcome=lambda job, out: outcomes.append(out),
                          watchers={"share": watcher}, run_changes=crash)
    assert scheduler.run_changed() == 1 and outcomes == [None]
    assert "secret-name" not in caplog.text and "asha@example.com" not in caplog.text


# --- the watcher ---------------------------------------------------------------------


@needs_watchdog
def test_a_path_is_ready_only_after_it_has_been_quiet(tmp_path):
    now = [100.0]
    watcher = ChangeWatcher(str(tmp_path), quiet_seconds=2.0, clock=lambda: now[0])
    watcher.note(str(tmp_path / "hr" / "a.txt"))
    watcher.note(str(tmp_path.parent / "elsewhere.txt"))  # outside the root: ignored
    now[0] += 1.0
    watcher.note(str(tmp_path / "b.txt"))
    assert watcher.take() == set()           # a.txt 1 s ago, b.txt just now
    now[0] += 1.0
    assert watcher.take() == {"hr/a.txt"}    # b.txt is still being written
    watcher.note(str(tmp_path / "b.txt"))    # ... and gets another event
    now[0] += 2.0
    assert watcher.take() == {"b.txt"}
    assert watcher.take() == set()           # handed over once

    watcher.note(str(tmp_path / "c.txt"))
    watcher.discard()
    now[0] += 5.0
    assert watcher.take() == set()
    watcher.stop()  # never started: must not raise


@needs_watchdog
def test_real_file_events_reach_the_watcher(tmp_path):
    watcher = ChangeWatcher(str(tmp_path), quiet_seconds=0.2)
    watcher.start()
    try:
        time.sleep(0.5)  # let the observer begin
        (tmp_path / "sub").mkdir()
        (tmp_path / "sub" / "new.txt").write_text("contact asha@example.com")
        found, deadline = set(), time.monotonic() + 15
        while "sub/new.txt" not in found and time.monotonic() < deadline:
            time.sleep(0.2)
            found |= watcher.take()
    finally:
        watcher.stop()
    assert "sub/new.txt" in found


@needs_watchdog
def test_a_watch_without_the_extra_fails_with_a_code(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "watchdog.observers", None)  # as if not installed
    with pytest.raises(JobConfigError) as error:
        ChangeWatcher(str(tmp_path))
    assert error.value.code == "watch_needs_the_watch_extra"


def test_a_job_can_ask_for_a_watch(tmp_path):
    assert make_job(tmp_path).watch is False
    job = make_job(tmp_path).model_copy(update={"watch": True})
    assert job.watch is True


# --- the real `serve`, end to end ----------------------------------------------------


@needs_watchdog
def test_cli_serve_reads_a_changed_file_without_waiting_for_the_next_full_run(env):  # noqa: F811
    import json
    import os
    import signal
    import subprocess

    job_file = env["tmp"] / "job.yaml"
    job_file.write_text(f"version: 1\nname: share\ninterval_minutes: 60\nwatch: true\n"
                        f"source: {{kind: fs, root: '{env['root']}'}}\n")
    proc = subprocess.Popen(
        [sys.executable, "-m", "pii_app.cli", "serve", "--job", str(job_file)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        env={**os.environ, "PII_STORE_URL": env["url"], "PII_HMAC_KEYRING": str(env["ring"]),
             "PII_NER_PROVIDER": "none", "PII_OCR": "off"},
    )
    try:
        first = json.loads(proc.stdout.readline())
        assert (first["status"], first["summary"]["new_findings"]) == ("completed", 1)
        time.sleep(1.0)  # the watcher is running by now
        (env["root"] / "new.txt").write_text("contact ravi@example.com")
        # The next full run is an hour away: this line can only come from the watch.
        second = json.loads(proc.stdout.readline())
        assert second["status"] == "changes"
        assert (second["summary"]["assets"], second["summary"]["new_findings"]) == ({"scanned": 1}, 1)
        assert "new.txt" not in json.dumps(second) and "ravi@example.com" not in json.dumps(second)
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=30) == 0
    finally:
        proc.kill()


# Regression (2026-11-16 /review of PR #2, state-machines and adversarial reviews):
# only changes runs that ended as changes/changes_partial were left out of the due
# time, so one that failed (root gone) or was skipped (source locked) pushed the
# next full listing back by a whole interval.
def test_a_failed_or_skipped_changes_run_does_not_push_back_the_full_run(watched):
    import shutil

    scheduler = Scheduler([watched["job"]], watched["store"], watched["run_one"])
    watched["run_one"](watched["job"])
    due = scheduler.due_ms(watched["job"])

    source_id = watched["store"].ensure_source("share", "fs")
    # Another process holds the source (started with the full run, so it moves nothing).
    _held, lease = watched["store"].start_run(source_id, {}, {}, stale_after_ms=10**9)
    watched["now"][0] += MINUTE  # within the lease's 120 s, so it still holds
    assert changes(watched, ["a.txt"]).status == "skipped_locked"
    assert scheduler.due_ms(watched["job"]) == due
    watched["store"].finish_run(lease, "completed", {})

    watched["now"][0] += 5 * MINUTE
    shutil.rmtree(watched["root"])
    assert changes(watched, ["a.txt"]).status == "failed"
    assert scheduler.due_ms(watched["job"]) == due


# Regression (TODOS, 2026-11-16 /review of PR #2): `serve` started every change watch
# outside the per-job guard, so one that failed to start stopped the whole process.
def test_a_watch_that_fails_to_start_leaves_the_others_running(capsys):
    from pii_app.cli import _start_watchers

    class Fine:
        started = False

        def start(self):
            self.started = True

    class Broken:
        def start(self):
            raise OSError(28, "inotify watch limit reached", "/data/private/path")

    fine = Fine()
    started = _start_watchers({"broken": Broken(), "share": fine})
    assert started == {"share": fine} and fine.started
    report = capsys.readouterr()
    assert json.loads(report.err) == {"job": "broken", "watch": "not_started",
                                      "error_type": "OSError"}
    assert "/data/private" not in report.err and report.out == ""


# gap T129: a changes run waits while a live run holds the source (a ledger run being read, or
# another process's run): the watcher keeps its paths, read once the source is free, never lost to
# a skipped_locked run.
def test_changes_wait_while_another_run_holds_the_source(watched):
    watcher, outcomes = FakeWatcher(), []
    scheduler = Scheduler([watched["job"]], watched["store"], watched["run_one"],
                          on_outcome=lambda job, out: outcomes.append(out.status),
                          watchers={"share": watcher}, run_changes=watched["run_changes"],
                          stale_after_ms=2 * MINUTE)
    scheduler.run_pending()
    source_id = watched["store"].ensure_source("share", "fs")
    _held, lease = watched["store"].start_run(source_id, {}, {}, stale_after_ms=10**9)
    watcher.ready = {"a.txt"}
    watched["now"][0] += MINUTE
    assert scheduler.run_changed() == 0 and watcher.ready == {"a.txt"}  # kept, not taken
    watched["store"].finish_run(lease, "completed", {})
    assert scheduler.run_changed() == 1 and watcher.ready == set()
    assert outcomes == ["completed", "changes"]  # no skipped_locked run in between


def test_a_stale_holder_does_not_hold_changes_back(watched):
    watcher = FakeWatcher()
    scheduler = Scheduler([watched["job"]], watched["store"], watched["run_one"],
                          watchers={"share": watcher}, run_changes=watched["run_changes"],
                          stale_after_ms=2 * MINUTE)
    scheduler.run_pending()
    source_id = watched["store"].ensure_source("share", "fs")
    watched["store"].start_run(source_id, {}, {}, stale_after_ms=10**9)  # then it died
    watcher.ready = {"a.txt"}
    watched["now"][0] += 2 * MINUTE + 1
    assert scheduler.run_changed() == 1  # its changes run takes the stale lease, as before


def test_a_change_feed_run_waits_while_another_run_holds_the_source(watched, monkeypatch):
    deltas = []
    scheduler = Scheduler([watched["job"]], watched["store"], watched["run_one"],
                          run_delta=lambda job: deltas.append(job.name),
                          stale_after_ms=2 * MINUTE)
    monkeypatch.setattr(scheduler, "delta_due_ms", lambda job: 0)  # due now
    source_id = watched["store"].ensure_source("share", "fs")
    _held, lease = watched["store"].start_run(source_id, {}, {}, stale_after_ms=10**9)
    assert scheduler.run_delta_due() == 0 and deltas == []
    watched["store"].finish_run(lease, "completed", {})
    scheduler.run_delta_due()
    assert deltas == ["share"]
