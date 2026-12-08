"""Built-in scheduler (gap C1): `privacy-scan serve --job a.yaml --job b.yaml`.

Runs each job every `interval_minutes`, one run at a time, in one process so
the model loads once.

  loop:
    due jobs (now >= last run start + interval): Scan Now first, then hot, warm and cold
    jobs, the higher risk tier found before first, then the most overdue (gap T112; an
    archive job is due only when asked for)
      -> run_job -> print outcome
    wait until the next due time (at most MAX_WAIT_SECONDS, then re-check:
    another process may have run a job meanwhile)
    stop requested (SIGTERM/SIGINT) -> finish the current run, then return

Jobs with `watch: true` are also read as their files change (gap C2):

    after the due jobs: for each watched job, the paths its watcher has ready
      -> run_changes(job, paths) -> print outcome   (a "changes" run)
    a full run forgets the job's pending changes first: it reads every file

gap T129, `serve --ledger`: each due full run is queued in the task ledger for the workers
(jobs/ledger.py) instead of read here; the watch's and the change feed's changes runs stay here.
A changes run waits while a live run holds the source (a ledger run being read, or another
process's run): the watcher keeps its paths, read once the source is free, never lost to a
skipped_locked run.

Due times come from the store (the latest full run start for the source), so a
restart neither reruns every job nor forgets an overdue one. web W23: the scheduler records
its jobs' sources and schedules as it starts, and says it is still looking at every pass; a
Scan Now asked for one of them in the web UI makes that job due at once, run for whoever
asked. A changes run
never pushes a full run back. Source leases
still keep a second scheduler or a manual `run` from overlapping a run.

A run that raises is logged with the job name and exception type only (never
the message, which can carry document text); its lease goes stale and the
next attempt marks it abandoned. Store errors propagate: the supervisor
restarts the process and the failure is visible. sap R18: the one exception is a revoked
source (source_revoked): its job is left out, logged with the code, at start and whenever its
run meets the revocation, and the other jobs go on.
"""

import logging
import threading
from collections.abc import Callable
from functools import partial
from typing import Any

from ..store.store import SCHEDULE_FIELDS, Store, StoreError, admission_key
from .jobs import Job, JobConfigError, RunOutcome

log = logging.getLogger(__name__)

MAX_WAIT_SECONDS = 60.0
NEVER_MS = 2**62  # gap T112: an archive job is never due on its own
WATCH_WAIT_SECONDS = 1.0  # how often pending changes are looked at


def revoked_outcome() -> RunOutcome:
    """sap R18 (review N4): what on_outcome gets for a job skipped because its source was
    revoked: no run, status skipped, the code; never a crash."""
    return RunOutcome(run_id="", status="skipped", summary={"code": "source_revoked"},
                      exit_code=0)


def check_jobs(jobs: list[Job]) -> None:
    names = [job.name for job in jobs]
    if len(set(names)) != len(names):
        raise JobConfigError("job_name_duplicate", sorted({n for n in names if names.count(n) > 1}))
    missing = [job.name for job in jobs if job.interval_minutes is None]
    if missing:
        raise JobConfigError("job_interval_missing", missing)


class Scheduler:
    def __init__(self, jobs: list[Job], store: Store, run_one: Callable[..., RunOutcome],
                 on_outcome: Callable[[Job, RunOutcome | None], None] = lambda job, out: None,
                 watchers: dict[str, Any] | None = None,
                 run_changes: Callable[[Job, set[str]], RunOutcome] | None = None,
                 run_delta: Callable[[Job], RunOutcome] | None = None,
                 stale_after_ms: int = 120_000):
        """watchers: job name -> an object with take(), discard() and stop() (watch.ChangeWatcher).
        run_delta: a changes run from a job's change feed (gap T117 S9c). stale_after_ms: how
        long a run's lease holds the source without a beat (changes runs wait meanwhile)."""
        check_jobs(jobs)
        self.jobs, self.store, self.run_one, self.on_outcome = jobs, store, run_one, on_outcome
        self.watchers, self.run_changes, self.run_delta = watchers or {}, run_changes, run_delta
        self.stale_after_ms = stale_after_ms
        self.source_ids: dict[str, str] = {}
        for job in jobs:
            try:
                self.source_ids[job.name] = store.ensure_source(job.name, job.source.kind)
            except StoreError as exc:
                if exc.code != "source_revoked":
                    raise
                self._revoked(job)
        self.jobs = [job for job in jobs if job.name in self.source_ids]
        store.register_job_sources({  # web W23: listed in the web UI, read-only
            self.source_ids[job.name]: {key: getattr(job, key) for key in SCHEDULE_FIELDS}
            for job in self.jobs})
        self.requested: dict[str, int] = {}  # web W23: source id -> when Scan Now was asked
        # A run can fail before it records anything in the store; remembering
        # local attempts keeps such a job from retrying in a tight loop.
        self.attempted_ms: dict[str, int] = {}

    def due_ms(self, job: Job) -> int:
        if self.source_ids[job.name] in self.requested:
            return 0  # web W23: asked for in the web UI
        if job.data_class == "archive":
            return NEVER_MS  # gap T112: read only when someone asks
        recorded = self.store.last_run_started_ms(self.source_ids[job.name])
        last = max(recorded or 0, self.attempted_ms.get(job.name, 0))
        if job.interval_minutes is None:  # check_jobs refuses such a job up front
            raise JobConfigError("job_interval_missing", [job.name])
        return 0 if last == 0 else last + job.interval_minutes * 60_000

    def run_pending(self, stop: threading.Event | None = None) -> int:
        """Run every job that is due now: those asked for first, then by data class, the risk
        tier earlier runs found and how overdue (gap T112). Returns runs started."""
        self.requested = self.store.job_sources_seen(list(self.source_ids.values()))
        now = self.store.clock()
        due = [(at, job) for job in self.jobs if (at := self.due_ms(job)) <= now]
        tiers = self.store.source_tiers([job.name for _, job in due]) if len(due) > 1 else {}
        due.sort(key=lambda pair: (self.source_ids[pair[1].name] not in self.requested,
                                   admission_key(pair[1].data_class, tiers.get(pair[1].name),
                                                 pair[0], pair[1].name)))
        started = 0
        for _, job in due:
            if stop is not None and stop.is_set():
                break
            started += 1
            self.attempted_ms[job.name] = self.store.clock()
            if job.name in self.watchers:
                self.watchers[job.name].discard()  # this run reads every file
            run = partial(self.run_one, job)
            if self.source_ids[job.name] in self.requested:
                taken, asked_by = self.store.take_job_request(self.source_ids[job.name])
                if taken:  # web W23: the run is the asker's (they may pause or stop it)
                    run = partial(self.run_one, job, started_by=asked_by)
            self.on_outcome(job, self._guarded(job, run))
        return started

    def _revoked(self, job: Job) -> None:
        """sap R18: a revoked source's job is fenced, never run again by this process; the
        others keep their schedule. Review N4: its file watch is stopped and let go."""
        log.warning("job skipped", extra={"job": job.name, "code": "source_revoked"})
        self.jobs = [kept for kept in self.jobs if kept.name != job.name]
        self.source_ids.pop(job.name, None)
        watcher = self.watchers.pop(job.name, None)
        if watcher is not None:
            watcher.stop()

    def _guarded(self, job: Job, run: Callable[[], RunOutcome]) -> RunOutcome | None:
        try:
            return run()
        except StoreError as exc:
            if exc.code != "source_revoked":
                raise
            self._revoked(job)  # revoked while this process ran (sap R18)
            return revoked_outcome()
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
            if self._busy(job):  # gap T129: the paths stay with the watcher until it is free
                continue
            paths = self.watchers[job.name].take()
            if not paths:
                continue
            started += 1
            self.on_outcome(job, self._guarded(job, partial(run_changes, job, paths)))
        return started

    def delta_due_ms(self, job: Job) -> int:
        """gap T117 S9c: when a job's next changes run from its change feed is due: every
        changes_every_minutes after its latest run of either kind, once a full run has taken a
        checkpoint (never before; never for an archive source or a job without changes)."""
        if (job.changes != "delta" or job.changes_every_minutes is None
                or job.data_class == "archive" or self.run_delta is None):
            return NEVER_MS
        source_id = self.source_ids[job.name]
        if self.store.change_checkpoint(source_id) is None:
            return NEVER_MS
        last = max(self.store.last_run_started_ms(source_id) or 0,
                   self.store.last_changes_started_ms(source_id) or 0)
        return last + job.changes_every_minutes * 60_000

    def run_delta_due(self, stop: threading.Event | None = None) -> int:
        """A changes run for every job whose change feed is due. Returns runs started."""
        run_delta = self.run_delta
        if run_delta is None:
            return 0
        started = 0
        for job in self.jobs:
            if stop is not None and stop.is_set():
                break
            if self.delta_due_ms(job) > self.store.clock() or self._busy(job):  # gap T129
                continue
            started += 1
            self.on_outcome(job, self._guarded(job, partial(run_delta, job)))
        return started

    def _busy(self, job: Job) -> bool:
        return self.store.source_busy(self.source_ids[job.name], self.stale_after_ms)

    def seconds_until_next(self) -> float:
        next_due = min((min(self.due_ms(job), self.delta_due_ms(job)) for job in self.jobs),
                       default=NEVER_MS)  # every job revoked: look again in a while
        limit = WATCH_WAIT_SECONDS if self.watchers else MAX_WAIT_SECONDS
        return max(0.0, min(limit, (next_due - self.store.clock()) / 1000))

    def serve(self, stop: threading.Event) -> None:
        while not stop.is_set():
            self.run_pending(stop)
            self.run_changed(stop)
            self.run_delta_due(stop)
            if stop.is_set():
                return
            stop.wait(self.seconds_until_next())
