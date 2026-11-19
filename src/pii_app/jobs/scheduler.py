"""Built-in scheduler (gap C1): `privacy-scan serve --job a.yaml --job b.yaml`.

Runs each job every `interval_minutes`, one run at a time, in one process so
the model loads once.

  loop:
    due jobs (now >= last run start + interval), most overdue first
      -> run_job -> print outcome
    wait until the next due time (at most MAX_WAIT_SECONDS, then re-check:
    another process may have run a job meanwhile)
    stop requested (SIGTERM/SIGINT) -> finish the current run, then return

Jobs with `watch: true` are also read as their files change (gap C2):

    after the due jobs: for each watched job, the paths its watcher has ready
      -> run_changes(job, paths) -> print outcome   (a "changes" run)
    a full run forgets the job's pending changes first: it reads every file

Due times come from the store (the latest full run start for the source), so a
restart neither reruns every job nor forgets an overdue one. A changes run
never pushes a full run back. Source leases
still keep a second scheduler or a manual `run` from overlapping a run.

A run that raises is logged with the job name and exception type only (never
the message, which can carry document text); its lease goes stale and the
next attempt marks it abandoned. Store errors propagate: the supervisor
restarts the process and the failure is visible.
"""

import logging
import threading
from collections.abc import Callable
from functools import partial
from typing import Any

from ..store.store import Store, StoreError
from .jobs import Job, JobConfigError, RunOutcome

log = logging.getLogger(__name__)

MAX_WAIT_SECONDS = 60.0
WATCH_WAIT_SECONDS = 1.0  # how often pending changes are looked at


def check_jobs(jobs: list[Job]) -> None:
    names = [job.name for job in jobs]
    if len(set(names)) != len(names):
        raise JobConfigError("job_name_duplicate", sorted({n for n in names if names.count(n) > 1}))
    missing = [job.name for job in jobs if job.interval_minutes is None]
    if missing:
        raise JobConfigError("job_interval_missing", missing)


class Scheduler:
    def __init__(self, jobs: list[Job], store: Store, run_one: Callable[[Job], RunOutcome],
                 on_outcome: Callable[[Job, RunOutcome | None], None] = lambda job, out: None,
                 watchers: dict[str, Any] | None = None,
                 run_changes: Callable[[Job, set[str]], RunOutcome] | None = None):
        """watchers: job name -> an object with take() and discard() (watch.ChangeWatcher)."""
        check_jobs(jobs)
        self.jobs, self.store, self.run_one, self.on_outcome = jobs, store, run_one, on_outcome
        self.watchers, self.run_changes = watchers or {}, run_changes
        self.source_ids = {job.name: store.ensure_source(job.name, job.source.kind)
                           for job in jobs}
        # A run can fail before it records anything in the store; remembering
        # local attempts keeps such a job from retrying in a tight loop.
        self.attempted_ms: dict[str, int] = {}

    def due_ms(self, job: Job) -> int:
        recorded = self.store.last_run_started_ms(self.source_ids[job.name])
        last = max(recorded or 0, self.attempted_ms.get(job.name, 0))
        if job.interval_minutes is None:  # check_jobs refuses such a job up front
            raise JobConfigError("job_interval_missing", [job.name])
        return 0 if last == 0 else last + job.interval_minutes * 60_000

    def run_pending(self, stop: threading.Event | None = None) -> int:
        """Run every job that is due now, most overdue first. Returns runs started."""
        now = self.store.clock()
        due = sorted((self.due_ms(job), job.name, job) for job in self.jobs)
        started = 0
        for due_at, _, job in due:
            if due_at > now or (stop is not None and stop.is_set()):
                break
            started += 1
            self.attempted_ms[job.name] = self.store.clock()
            if job.name in self.watchers:
                self.watchers[job.name].discard()  # this run reads every file
            self.on_outcome(job, self._guarded(job, partial(self.run_one, job)))
        return started

    def _guarded(self, job: Job, run: Callable[[], RunOutcome]) -> RunOutcome | None:
        try:
            return run()
        except StoreError:
            raise
        except Exception as exc:  # keep other jobs running; never log the message
            log.error("scheduled run crashed",
                      extra={"job": job.name, "error_type": type(exc).__name__})
            return None

    def run_changed(self, stop: threading.Event | None = None) -> int:
        """A changes run for every watched job with changes ready. Returns runs started."""
        run_changes = self.run_changes
        if run_changes is None:  # no changes runner, no watchers (serve passes both)
            return 0
        started = 0
        for job in self.jobs:
            if job.name not in self.watchers or (stop is not None and stop.is_set()):
                continue
            paths = self.watchers[job.name].take()
            if not paths:
                continue
            started += 1
            self.on_outcome(job, self._guarded(job, partial(run_changes, job, paths)))
        return started

    def seconds_until_next(self) -> float:
        next_due = min(self.due_ms(job) for job in self.jobs)
        limit = WATCH_WAIT_SECONDS if self.watchers else MAX_WAIT_SECONDS
        return max(0.0, min(limit, (next_due - self.store.clock()) / 1000))

    def serve(self, stop: threading.Event) -> None:
        while not stop.is_set():
            self.run_pending(stop)
            self.run_changed(stop)
            if stop.is_set():
                return
            stop.wait(self.seconds_until_next())
