"""Built-in scheduler (C1): `privacy-scan serve --job a.yaml --job b.yaml`.

Runs each job every `interval_minutes`, one run at a time, in one process so
the model loads once.

  loop:
    due jobs (now >= last run start + interval), most overdue first
      -> run_job -> print outcome
    wait until the next due time (at most MAX_WAIT_SECONDS, then re-check:
    another process may have run a job meanwhile)
    stop requested (SIGTERM/SIGINT) -> finish the current run, then return

Due times come from the store (the latest run start for the source), so a
restart neither reruns every job nor forgets an overdue one. Source leases
still keep a second scheduler or a manual `run` from overlapping a run.

A run that raises is logged with the job name and exception type only (never
the message, which can carry document text); its lease goes stale and the
next attempt marks it abandoned. Store errors propagate: the supervisor
restarts the process and the failure is visible.
"""

import logging
import threading
from collections.abc import Callable

from .jobs import Job, JobConfigError, RunOutcome
from .store import Store, StoreError

log = logging.getLogger(__name__)

MAX_WAIT_SECONDS = 60.0


def check_jobs(jobs: list[Job]) -> None:
    names = [job.name for job in jobs]
    if len(set(names)) != len(names):
        raise JobConfigError("job_name_duplicate", sorted({n for n in names if names.count(n) > 1}))
    missing = [job.name for job in jobs if job.interval_minutes is None]
    if missing:
        raise JobConfigError("job_interval_missing", missing)


class Scheduler:
    def __init__(self, jobs: list[Job], store: Store, run_one: Callable[[Job], RunOutcome],
                 on_outcome: Callable[[Job, RunOutcome | None], None] = lambda job, out: None):
        check_jobs(jobs)
        self.jobs, self.store, self.run_one, self.on_outcome = jobs, store, run_one, on_outcome
        self.source_ids = {job.name: store.ensure_source(job.name, job.source.kind)
                           for job in jobs}
        # A run can fail before it records anything in the store; remembering
        # local attempts keeps such a job from retrying in a tight loop.
        self.attempted_ms: dict[str, int] = {}

    def due_ms(self, job: Job) -> int:
        recorded = self.store.last_run_started_ms(self.source_ids[job.name])
        last = max(recorded or 0, self.attempted_ms.get(job.name, 0))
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
            try:
                outcome = self.run_one(job)
            except StoreError:
                raise
            except Exception as exc:  # keep other jobs running; never log the message
                log.error("scheduled run crashed",
                          extra={"job": job.name, "error_type": type(exc).__name__})
                outcome = None
            self.on_outcome(job, outcome)
        return started

    def seconds_until_next(self) -> float:
        next_due = min(self.due_ms(job) for job in self.jobs)
        return max(0.0, min(MAX_WAIT_SECONDS, (next_due - self.store.clock()) / 1000))

    def serve(self, stop: threading.Event) -> None:
        while not stop.is_set():
            self.run_pending(stop)
            if stop.is_set():
                return
            stop.wait(self.seconds_until_next())
