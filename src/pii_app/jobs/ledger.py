"""Ledger runs (gap T114; the scale plan's S4b): one run's work shared by many workers through the
task ledger (store table tasks, PostgreSQL only).

  privacy-scan run --job a.yaml --ledger
      the run starts as run_job's does (the source's lease, its versions) and holds one
      discovery task; the command returns at once ("queued")
  python -m pii_app.worker --role all          (any number, on any machine with the job's secrets)
      loop: stale claims swept back (or dead after 3 attempts)
            runs with no task left open finished: completed, partial, or failed when the
              discovery failed
            claim a task (SKIP LOCKED) and do it, beating its heartbeat meanwhile:
              discover: the listing a page at a time into read tasks (raw references sealed
                        under PII_LEDGER_KEY_FILE, one task per object)
              read:     _scan_asset, as run_job reads an object, its writes and the task done in
                        one transaction fenced on the claim and the run's lease

A provider that asks to be left alone past what is slept (gap T117, connectors/budget.py): the
task waits in the ledger until then (defer_task), holding no worker, up to MAX_DEFERRALS times;
then the object is recorded throttled as in a plain run. The run's budget is every worker's.
While a run's tasks wait so, each live worker's loop renews its lease (gap T127), so no new run
takes the source meanwhile; a run whose workers all stopped still goes stale.
A rotating OAuth credential (Outreach) is the run's too: its workers share one access token,
refreshed one at a time under the store's lock (jobs/credentials.py, gap T117 S9b).

A reviewer's Pause or Stop reaches the run's tasks (gap T118): no task is given out once one is
asked for, the claims in hand end at their object, and then the run is paused (tasks kept, Resume
goes on as the same run) or stopped (the rest cancelled, what was read counted); store.py
finish_ledger_runs and control_run.

A worker reads a run only with the detection settings the run started with (scan_config_hash,
with any copybooks' layouts), so every object of a run is read alike; another's claim fails with
ledger_config_mismatch.
Alerts (gap T122): each object's commit keeps its new findings by data type and tier and any
schema drift; the run's last transaction enqueues the events run_job would (compose_events), and
the worker that ended it delivers them. Retention rules (gap T123): every worker judges the run's
objects against the date the run started, recorded with its versions. Bulk discovery stays read
only (gap T128, infra R29): a job whose transform runs after each run is refused
(ledger_unsupported); `privacy-scan transform --job` writes the copy when someone asks for it.
Copybooks (gap T125): the run's settings hash holds its copybooks' layouts, as run_job's does; a
worker whose own copybooks differ reads nothing (ledger_config_mismatch). Change feeds (gap T126):
a job with changes: delta has its discovery take the change checkpoint before it lists and keep
it with the task; the run keeps it as the source's when it ends completed or partial, and the
changes runs between full runs stay plain runs (`run --changes`). Watches (gap T129): `serve
--ledger` queues each due full run here and keeps the watch's changes runs in its own process,
waiting while a run holds the source. Saved sources (web UI) keep running in the upload worker.
"""

import logging
import threading
import time
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from functools import partial
from typing import Any

import sqlalchemy as sa

from ..audit.keys import KeyRing, LedgerKey
from ..connectors.base import SourceError, discovery, mask_locator
from ..connectors.budget import Budget
from ..connectors.budget import using as using_budget
from ..connectors.partition import (
    PartitionPlan,
    validate_partition_chunk,
    validate_partition_plan,
)
from ..connectors.sap_contract import bind_connector_contract, capabilities_of
from ..connectors.tokens import using as using_tokens
from ..pipeline import Pipeline
from ..settings import Settings
from ..store.store import (
    AssetRecord,
    LeaseLost,
    PartitionClaim,
    Store,
    StoreError,
    TaskClaim,
    new_by_label,
)
from .alerts import build_sink, drain
from .credentials import SharedTokens
from .jobs import (
    EXIT_OK,
    Job,
    JobConfigError,
    RunnerConfig,
    RunOutcome,
    _scan_asset,
    _schema_drift,
    baseline_manifest,
    build_connector,
    run_versions,
    scan_config_hash,
    source_budget,
    with_layouts,
)
from .tasks import (
    LedgerError,
    object_key,
    seal_partition_checkpoint,
    seal_partition_ref,
    seal_ref,
    unseal_partition_checkpoint,
    unseal_partition_ref,
    unseal_ref,
)

log = logging.getLogger(__name__)

_UNREAD = object()  # gap T122: the asset's earlier state not asked for yet
DISCOVER_KEY = "discover"  # a run's discovery task (an object key is 64 hex characters)
PROGRESS_SECONDS = 5.0
MAX_DEFERRALS = 12  # gap T117: then the object is recorded throttled, never waited on forever
MISMATCH_WAIT_MS = 60_000  # gap T114: a task handed back for a worker that reads as the run does
CRASH_RETRY_MS = 60_000  # gap T114: a task whose read raised what no one expected, tried again
PARTITION_FINDING_BATCH = 1000


def check_ledger_job(job: Job) -> None:
    """What a ledger run does not do is refused by field, never dropped."""
    fields = [name for name, value in (
        # gap T128 (infra R29): bulk discovery stays read only, no copy written after it
        ("transform.after_each_run", job.transform is not None and job.transform.after_each_run),
        # gap T144: a log file's offset is kept per object by plain runs; not in a ledger run yet
        ("source.kind", job.source.kind == "logs"),
        ) if value]
    if fields:
        raise JobConfigError("ledger_unsupported", fields)


def start_ledger_run(job: Job, *, store: Store, pipeline: Pipeline, keyring: KeyRing,
                     settings: Settings, config: RunnerConfig,
                     ledger_key: LedgerKey | None, started_by: str | None = None) -> RunOutcome:
    """The run, queued as one discovery task for the ledger's workers. started_by: who asked
    for it in the web UI (a Scan Now that `serve --ledger` queued; gap T129), who may control it."""
    store.require_ledger()
    if ledger_key is None:
        raise JobConfigError("ledger_key_not_configured")
    check_ledger_job(job)
    if job.retention_rules_ref:  # gap T123: unreadable rules stop the run before it starts
        _rules(job)
    source_id = store.ensure_source(job.name, job.source.kind)
    completed_before = store.count_runs(source_id, ("completed", "partial"))
    full_rescan = completed_before % job.full_rescan_every == job.full_rescan_every - 1
    config_hash = scan_config_hash(pipeline, settings)
    if getattr(job.source, "copybooks", None):  # gap T125: a bad copybook stops it here
        config_hash = with_layouts(config_hash, build_connector(job, keyring))
    protocol_version = getattr(job.source, "odata_version", None)
    config_hash = bind_connector_contract(config_hash, job.source.kind, protocol_version)
    versions = {**run_versions(pipeline, keyring, config_hash, job.source.kind,
                               store.schema_revision(), protocol_version),
                # gap T123: the run's date for retention, the same for every worker
                "ledger": {"full_rescan": full_rescan, "first_run": completed_before == 0,
                           "now_ms": store.clock(), "retention": bool(job.retention_rules_ref)},
                "baseline": baseline_manifest(job, keyring, config_hash, store.clock())}  # gap T120
    # gap T114: the discovery is added with the run, in one transaction
    run_id, lease = store.start_run(source_id, job.model_dump(mode="json"), versions,
                                    stale_after_ms=int(config.stale_after_seconds * 1000),
                                    started_by=started_by,
                                    first_tasks=[{"id": str(uuid.uuid4()), "kind": "discover",
                                                  "object_key": DISCOVER_KEY}])
    if lease is None:
        return RunOutcome(run_id, "skipped_locked", {}, EXIT_OK)
    if job.alerts:  # gap T122: what earlier runs left pending goes first, as run_job sends it
        drain(store, source_id, job.name, [build_sink(a) for a in job.alerts],
              int(config.claim_ttl_seconds * 1000))
    return RunOutcome(run_id, "queued", {}, EXIT_OK)


def _rules(job: Job) -> Any:
    """gap T123: the job's retention rules, as run_job loads them (a broken file is its code)."""
    from ..policy.retention_policy import RetentionConfigError, load_rules

    try:
        return load_rules(str(job.retention_rules_ref))
    except RetentionConfigError as exc:
        raise JobConfigError(exc.code, exc.fields) from None


def compose_events(snapshot: dict[str, Any], versions: dict[str, Any] | None, run_id: str,
                   status: str, summary: dict[str, Any],
                   found: Iterable[Any]) -> list[tuple[str, dict[str, Any]]]:
    """gap T122: a ledger run's alert events from its tasks' outcomes, as run_job composes
    them: new findings by data type and tier with the objects' ids (masked locators only for a
    destination with include_paths), the failures of a partial run, and schema drift (tables
    changed; new tables once the source has had a run). Nothing when the job has no alerts."""
    job = Job.model_validate(snapshot)
    if not job.alerts:
        return []
    by_entity: dict[str, int] = {}
    by_tier: dict[str, int] = {}
    asset_ids: list[Any] = []
    locators: list[Any] = []
    drifted: list[dict[str, Any]] = []
    new_tables: list[Any] = []
    first_run = bool((versions or {}).get("ledger", {}).get("first_run", False))
    for task in found:
        outcome = task.outcome or {}
        if task.kind != "read" or task.status != "done" or "asset_id" not in outcome:
            continue
        for label, count in outcome.get("new_by", {}).items():
            entity, tier = label.split("|", 1)
            by_entity[entity] = by_entity.get(entity, 0) + count
            by_tier[tier] = by_tier.get(tier, 0) + count
        # The events name at most 200 of each: no more is kept while the tasks go by (a run's
        # tasks are read a block at a time, never all held; gap T114).
        if outcome.get("new_by") and len(asset_ids) < 200:
            asset_ids.append(outcome["asset_id"])
            locators.append(task.locator)
        if outcome.get("drift") and len(drifted) < 200:
            drifted.append({"asset_id": outcome["asset_id"], **outcome["drift"]})
        if outcome.get("first_seen") and not first_run and len(new_tables) < 200:
            new_tables.append(outcome["asset_id"])
    events: list[tuple[str, dict[str, Any]]] = []
    if by_entity:
        payload: dict[str, Any] = {"run_id": run_id, "new_findings": sum(by_entity.values()),
                                   "by_entity": by_entity, "by_tier": by_tier,
                                   "asset_ids": asset_ids[:200]}
        if any(alert.include_paths for alert in job.alerts):
            payload["locators"] = locators[:200]
        events.append(("new_findings", payload))
    if status == "partial" and summary.get("failures"):
        events.append(("run_partial", {"run_id": run_id, "failures": summary["failures"]}))
    if drifted or new_tables:  # gap C4: masked column names, no values
        events.append(("schema_drift", {"run_id": run_id, "tables": drifted[:200],
                                        "new_table_asset_ids": new_tables[:200]}))
    return events


@dataclass
class _RunContext:
    connector: Any
    connector_kind: str
    config_hash: str
    full_rescan: bool
    budget: Budget  # gap T117: the provider budget every worker of the run shares
    rules: Any = None  # gap T123: the job's retention rules and the run's date
    now_ms: int = 0
    feed: bool = False  # gap T126: the discovery takes the change checkpoint
    key_id: str | None = None  # gap T114: the key ring's active key the run started with


def _counted(connector: Any) -> dict[str, int]:
    """gap T134: the connector's own counters (objects it skipped and why), counts only."""
    stats = getattr(connector, "stats", None) or {}
    return {k: v for k, v in stats.items() if isinstance(v, int) and not isinstance(v, bool)}


def _grown(before: dict[str, int], after: dict[str, int], every: bool = False) -> dict[str, int]:
    """How much each counter grew during one task (every: zeros too, so the run's summary names
    each counter as run_job's does)."""
    return {k: v - before.get(k, 0) for k, v in after.items() if every or v != before.get(k, 0)}


class _Deferral(Exception):
    """gap T117: the task's provider asked to be left alone until until_ms."""

    def __init__(self, until_ms: int):
        self.until_ms = until_ms


class _TaskStore:
    """The store as _scan_asset sees it in a ledger run: its one record_asset is the task's
    commit (with what became of the object), every read is the store's own."""

    def __init__(self, store: Store, claim: TaskClaim, budget: Budget | None = None,
                 counted: Any = None):
        self._store, self._claim, self._budget = store, claim, budget
        self._counted = counted  # gap T134: the connector counters this read grew
        self._found = self._new = 0  # gap T115: what the earlier parts of a table wrote
        self._new_by: dict[str, int] = {}
        self._before: Any = _UNREAD  # gap T122: the asset as it was before this run read it

    def _drift(self, lease: Any, asset: AssetRecord) -> dict[str, Any]:
        """gap T122: a table's schema drift and whether it is new, against the asset as it was
        before the run's first part was written (as _scan_asset tells run_job)."""
        if "column_names" not in asset.metadata or asset.coverage.startswith("failed:"):
            return {}
        if self._before is _UNREAD:
            self._before = self._store.asset_state(lease.source_id, asset.locator)
        return {"drift": _schema_drift(self._before, asset.metadata),
                "first_seen": self._before is None}

    def record_asset(self, lease: Any, asset: AssetRecord, stored: list[Any] | None,
                     events: Any = None, looked_for: set[str] | None = None,
                     carried: bool = False) -> dict[str, Any]:
        if asset.coverage.startswith("reading:"):  # gap T115: a part, not the last
            if self._before is _UNREAD and "column_names" in asset.metadata:
                self._before = self._store.asset_state(lease.source_id, asset.locator)
            result = self._store.commit_task(self._claim, asset, stored, events, looked_for,
                                             done=False, carried=carried)
            self._found += len(stored or [])
            self._new += len(result["new_keys"])
            for label, n in new_by_label(stored, result["new_keys"]).items():
                self._new_by[label] = self._new_by.get(label, 0) + n
            return result
        failed = asset.coverage.startswith("failed:")
        until = self._budget.deferred_until if self._budget is not None else None
        if asset.coverage == "failed:throttled" and until is not None \
                and self._claim.deferrals < MAX_DEFERRALS:
            raise _Deferral(until)  # gap T117: not a failure yet: the task waits in the ledger
        outcome: dict[str, Any] = (
            {"result": "failed", "failure": asset.coverage.split(":", 1)[1]} if failed
            else {"result": "skipped_unchanged"} if stored is None
            else {"result": "scanned", "found": self._found + len(stored)})
        if any(item.get("status") == "exceeds" for item in asset.metadata.get("retention", [])):
            outcome["exceeds_retention"] = True  # gap T123: counted in the run's summary
        grown = self._counted() if self._counted is not None else {}
        if grown:
            outcome["connector"] = grown  # gap T134: added up in the run's summary
        return self._store.commit_task(self._claim, asset, stored, events, looked_for,
                                       outcome={**outcome, "new": self._new,
                                                "new_by": self._new_by,
                                                **self._drift(lease, asset)}, carried=carried)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._store, name)


class _Beat(threading.Thread):
    """The claim's heartbeat while its task is done; a lost claim is noted, never raised here."""

    def __init__(self, store: Store, claim: TaskClaim | PartitionClaim, interval: float):
        super().__init__(daemon=True)
        self.store, self.claim, self.interval = store, claim, interval
        self.stop = threading.Event()

    def run(self) -> None:
        while not self.stop.wait(self.interval):
            try:
                if isinstance(self.claim, PartitionClaim):
                    self.store.heartbeat_partition(self.claim)
                else:
                    self.store.heartbeat_task(self.claim)
            except LeaseLost:
                return
            except sa.exc.DBAPIError as exc:  # a database blip: beat again next time, never stop
                log.warning("ledger_heartbeat_failed %s", type(exc).__name__)


class LedgerWorker:
    def __init__(self, store: Store, pipeline: Pipeline, keyring: KeyRing, settings: Settings,
                 ledger_key: LedgerKey, *, name: str, config: RunnerConfig,
                 max_attempts: int = 3):
        store.require_ledger()
        self.store, self.pipeline, self.keyring, self.settings = store, pipeline, keyring, settings
        self.key, self.name, self.config, self.max_attempts = ledger_key, name, config, max_attempts
        self.config_hash = scan_config_hash(pipeline, settings)
        self._contexts: dict[str, _RunContext] = {}
        self._progress_at = 0.0

    def step(self) -> bool:
        """One pass: sweep, finish what is done, do one task. False when there was nothing."""
        stale_ms = int(self.config.stale_after_seconds * 1000)
        swept = self.store.sweep_tasks(stale_ms, self.max_attempts)
        swept_partitions = self.store.sweep_partitions(stale_ms, self.max_attempts)
        self.store.keep_waiting_runs(int(self.config.heartbeat_seconds * 1000))  # gap T127
        finished = self.store.finish_ledger_runs(compose_events)
        for run_id in finished:
            self._close(run_id)
            self._deliver(run_id)
        claims = self.store.claim_tasks(self.name, limit=1)
        for claim in claims:
            self._do(claim)
        partition_claims = self.store.claim_partitions(self.name, limit=1)
        for partition_claim in partition_claims:
            self._do_partition(partition_claim)
        # Progress at most every PROGRESS_SECONDS, not after every task (each is a count over
        # the run's tasks); a run no longer running (ended by another worker) is let go here.
        if time.monotonic() - self._progress_at >= PROGRESS_SECONDS:
            self._progress_at = time.monotonic()
            for run_id in list(self._contexts):
                if not self.store.ledger_progress(run_id):
                    self._close(run_id)
        return bool(claims or partition_claims or finished or any(swept.values())
                    or any(swept_partitions.values()))

    def serve(self, stop: threading.Event, idle_seconds: float = 2.0,
              max_wait_seconds: float = 60.0) -> None:
        """Step until stopped. gap T133 (infra T12, F12): a database that drops (restarted,
        failed over, restored) ends no worker: the error's type is logged, never its text, and
        the worker waits, twice as long each time up to max_wait_seconds, then goes on. A claim
        it held then goes stale and is claimed again; its writes were fenced, so none is kept
        twice. Any other error still ends the worker."""
        waited = 0.0
        while not stop.is_set():
            try:
                busy = self.step()
            except sa.exc.DBAPIError as exc:
                if not (isinstance(exc, sa.exc.OperationalError) or exc.connection_invalidated):
                    raise
                waited = min(max_wait_seconds, max(idle_seconds, waited * 2))
                log.warning("ledger_database_unavailable %s; waiting %.0f s",
                            type(exc.orig).__name__ if exc.orig is not None else
                            type(exc).__name__, waited)
                stop.wait(waited)
                continue
            waited = 0.0
            if not busy:
                stop.wait(idle_seconds)

    def _close(self, run_id: str) -> None:
        context = self._contexts.pop(run_id, None)
        if context is not None and hasattr(context.connector, "close"):
            context.connector.close()

    def _deliver(self, run_id: str) -> None:
        """gap T122: the alert events a run this worker ended left in the outbox, sent to its
        job's destinations (at least once; what fails stays pending for the next run)."""
        snapshot, _versions = self.store.run_job_state(run_id)
        job = Job.model_validate(snapshot)
        source_id = self.store.source_id(job.name) if job.alerts else None
        if source_id is not None:
            drain(self.store, source_id, job.name, [build_sink(a) for a in job.alerts],
                  int(self.config.claim_ttl_seconds * 1000))

    def _context(self, claim: TaskClaim | PartitionClaim) -> _RunContext:
        if claim.run_id not in self._contexts:
            snapshot, versions = self.store.run_job_state(claim.run_id)
            job = Job.model_validate(snapshot)
            ledger_versions = versions.get("ledger", {})
            rules = _rules(job) if job.retention_rules_ref else None
            now_ms = int(ledger_versions.get("now_ms", 0))
            connector = build_connector(job, self.keyring)
            if rules and hasattr(connector, "retention_rules"):  # gap T123, as run_job
                connector.retention_rules, connector.now_ms = rules, now_ms
            feed = job.changes == "delta"
            if feed:  # gap T126: folder names kept as keyed digests in the checkpoint, as run_job
                connector.name_digest = partial(self.keyring.mac, "change-folder")
                connector.digest_key_id = self.keyring.active
            self._contexts[claim.run_id] = _RunContext(
                connector, job.source.kind, str(versions["scan_config_hash"]),
                bool(ledger_versions.get("full_rescan", False)),
                source_budget(job, self.store), rules, now_ms, feed, versions.get("key_id"))
        return self._contexts[claim.run_id]

    def _do(self, claim: TaskClaim) -> None:
        beat = _Beat(self.store, claim, self.config.heartbeat_seconds)
        beat.start()
        try:
            try:
                context = self._context(claim)
            except (JobConfigError, SourceError) as exc:
                self._failed(claim, exc.code)
                return
            # gap T125: with this worker's own copybooks, as the run started with them; and the
            # run's key ring (locators masked and values fingerprinted under one key; gap T114)
            expected_hash = bind_connector_contract(
                with_layouts(self.config_hash, context.connector), context.connector_kind,
                getattr(context.connector, "odata_version", None))
            if context.config_hash != expected_hash \
                    or context.key_id not in (None, self.keyring.active):
                self._mismatch(claim)
                return
            context.budget.deferred_until = None
            with using_budget(context.budget), \
                    using_tokens(SharedTokens(self.store, self.key, claim.run_id)):
                if claim.kind == "discover":
                    self._discover(claim, context)
                else:
                    self._read(claim, context)
        except LeaseLost:  # replaced, or the run lost its source: it writes nothing more
            log.info("task given up: claim lost", extra={"task_id": claim.task_id})
        except Exception as exc:  # noqa: BLE001
            # gap T114: what no one expected (a connector's bug, an error left unwrapped) fails
            # this task, tried again up to its attempts, never the worker: one object would
            # otherwise end every worker that claims it. A database that dropped is serve's.
            if isinstance(exc, sa.exc.DBAPIError) and (
                    isinstance(exc, sa.exc.OperationalError) or exc.connection_invalidated):
                raise
            log.warning("ledger_task_crashed %s", type(exc).__name__,
                        extra={"task_id": claim.task_id})
            try:
                self.store.fail_task(claim, "task_crashed", retry_after_ms=CRASH_RETRY_MS,
                                     max_attempts=self.max_attempts)
            except LeaseLost:
                pass
        finally:
            beat.stop.set()
            beat.join(timeout=5)

    def _mismatch(self, claim: TaskClaim) -> None:
        """gap T114: this worker reads with other settings or another key ring than the run
        started with (a rolling upgrade): the task is handed back, unattempted, for a worker that
        reads as the run does; after MAX_DEFERRALS hand-backs it fails (ledger_config_mismatch)."""
        if claim.deferrals < MAX_DEFERRALS:
            self.store.defer_task(claim, "ledger_config_mismatch",
                                  self.store.clock() + MISMATCH_WAIT_MS)
        else:
            self._failed(claim, "ledger_config_mismatch")

    def _failed(self, claim: TaskClaim, code: str) -> None:
        if claim.kind == "discover":
            self.store.fail_ledger_run(claim, code)
            self._deliver(claim.run_id)  # its run_failed alert now, not at the next run
        else:
            self.store.fail_task(claim, code)

    def _discover(self, claim: TaskClaim, context: _RunContext) -> None:
        pages, cursor, link = discovery(context.connector), None, None
        before = _counted(context.connector)  # gap T134: what the listing skipped, and why
        try:
            if context.feed:  # gap T126: taken before the listing, so no change made meanwhile
                link = context.connector.change_checkpoint()  # is missed (as run_job)
            while True:
                page = pages.discover(cursor)
                items = []
                for ref in page.items:
                    task_id = str(uuid.uuid4())
                    items.append({
                        "id": task_id, "kind": "read",
                        "object_key": object_key(self.key, claim.run_id, ref.locator),
                        "locator": mask_locator(ref.locator, self.keyring.fingerprint),
                        "ref_sealed": seal_ref(self.key, claim.run_id, task_id, ref)})
                self.store.add_tasks(claim.lease, items, claim)
                cursor = page.cursor
                if cursor is None:
                    break
        except (SourceError, LedgerError) as exc:
            until = context.budget.deferred_until
            if exc.code.endswith("_throttled") and until is not None \
                    and claim.deferrals < MAX_DEFERRALS:  # gap T117: listed again at that time
                self.store.defer_task(claim, exc.code, until)
                return
            self.store.fail_ledger_run(claim, exc.code)
            self._deliver(claim.run_id)
            return
        # gap T126: the checkpoint and the folder map this listing built (ids and keyed digests),
        # kept by the run when it ends completed or partial
        outcome: dict[str, Any] = {
            "connector": _grown(before, _counted(context.connector), every=True)}
        if link is not None:
            outcome["checkpoint"] = context.connector.checkpoint_state(link)
        self.store.finish_task(claim, outcome=outcome)
        self.store.ledger_progress(claim.run_id)

    def _read(self, claim: TaskClaim, context: _RunContext) -> None:
        if claim.ref_sealed is None:
            self.store.fail_task(claim, "ledger_ref_missing")
            return
        try:
            ref = unseal_ref(self.key, claim.run_id, claim.task_id, claim.ref_sealed)
        except LedgerError as exc:
            self.store.fail_task(claim, exc.code)
            return
        locator = mask_locator(ref.locator, self.keyring.fingerprint)
        try:
            capabilities = capabilities_of(context.connector)
            if (capabilities is not None and capabilities.partitioning != "none"
                    and getattr(context.connector, "mode", None) == "full"
                    and context.rules is None and not context.feed):
                planner = getattr(context.connector, "plan_partitions", None)
                if not callable(planner):
                    self.store.fail_task(claim, "sap_partition_provider_unsupported")
                    return
                # sap R9: only the plan's own ValueError is sap_partition_plan_invalid; a read's
                # unexpected error stays task_crashed and is retried (gap T114)
                try:
                    plan = planner(ref)
                    if not isinstance(plan, PartitionPlan):
                        raise ValueError("sap_partition_plan_invalid")
                    validate_partition_plan(
                        plan, partitioning=capabilities.partitioning,
                        consistent_snapshot=capabilities.consistent_snapshot)
                    items = []
                    for part in plan.partitions:
                        sealed, digest = seal_partition_ref(
                            self.key, claim.run_id, part.partition_id, ref,
                            {"consistency_id": plan.consistency_id,
                             "descriptor": part.descriptor})
                        items.append({"partition_id": part.partition_id, "ref_sealed": sealed,
                                      "ref_digest": digest})
                except ValueError:
                    self.store.fail_task(claim, "sap_partition_plan_invalid")
                    return
                asset_key = object_key(self.key, claim.run_id, ref.locator)
                self.store.register_partitions(claim.lease, asset_key, plan.plan_version,
                                               locator, items)
                self.store.finish_task(claim, outcome={"result": "partitioned",
                                                       "partition_count": len(items)})
                self.store.ledger_progress(claim.run_id)
                return
            before = _counted(context.connector)

            def counted() -> dict[str, int]:
                return _grown(before, _counted(context.connector))

            _scan_asset(_TaskStore(self.store, claim, context.budget,  # type: ignore[arg-type]
                                   counted),
                        claim.lease, context.connector, self.pipeline, self.keyring,
                        self.settings, ref, locator, context.config_hash, context.full_rescan,
                        context.rules, context.now_ms)
        except _Deferral as deferral:
            self.store.defer_task(claim, "throttled", deferral.until_ms)
        except StoreError as exc:
            if exc.code == "partition_manifest_conflict":
                self.store.fail_task(claim, exc.code)
            else:
                raise
        except SourceError as exc:  # the source went away: this object later, or another worker
            self.store.fail_task(claim, exc.code, retry_after_ms=60_000,
                                 max_attempts=self.max_attempts)

    def _do_partition(self, claim: PartitionClaim) -> None:
        """Read one provider partition into provisional findings and publish only as a full plan.

        Provider/runtime errors leave the fenced claim for the stale-claim reaper, which retries
        from the last sealed checkpoint and eventually marks exhausted work failed.
        """
        beat = _Beat(self.store, claim, self.config.heartbeat_seconds)
        beat.start()
        context = None
        try:
            context = self._context(claim)
            expected_hash = bind_connector_contract(
                with_layouts(self.config_hash, context.connector), context.connector_kind,
                getattr(context.connector, "odata_version", None))
            if context.config_hash != expected_hash or context.key_id not in (
                    None, self.keyring.active):
                self._fail_partition(claim, "ledger_config_mismatch")
                return
            capabilities = capabilities_of(context.connector)
            reader = getattr(context.connector, "read_partition", None)
            if (capabilities is None or capabilities.partitioning == "none"
                    or not capabilities.consistent_snapshot or not callable(reader)):
                self._fail_partition(claim, "sap_partition_provider_unsupported")
                return
            ref, sealed_plan = unseal_partition_ref(
                self.key, claim.run_id, claim.partition_id, claim.ref_sealed)
            consistency_id = sealed_plan.get("consistency_id")
            descriptor = sealed_plan.get("descriptor")
            if (not isinstance(consistency_id, str) or len(consistency_id) != 64
                    or not isinstance(descriptor, dict)):
                self._fail_partition(claim, "sap_partition_plan_invalid")
                return
            checkpoint = unseal_partition_checkpoint(
                self.key, claim.run_id, claim.partition_id, claim.checkpoint_sealed)
            final_chunk = None
            pending_checkpoint = claim.checkpoint_sealed
            context.budget.deferred_until = None
            with using_budget(context.budget), \
                    using_tokens(SharedTokens(self.store, self.key, claim.run_id)):
                for chunk in reader(ref, descriptor, checkpoint):
                    if self.store.run_control(claim.run_id) is not None:
                        self.store.release_partition(claim)
                        return
                    if final_chunk is not None:
                        raise ValueError("sap_partition_outcome_early")
                    validate_partition_chunk(chunk, consistency_id)
                    batch = []
                    for document in chunk.documents:
                        batch.extend(self.pipeline.scan_document_split(
                            document, self.keyring.fingerprint))
                        while len(batch) >= PARTITION_FINDING_BATCH:
                            self.store.stage_partition_findings(
                                claim, batch[:PARTITION_FINDING_BATCH])
                            del batch[:PARTITION_FINDING_BATCH]
                    if batch:
                        self.store.stage_partition_findings(claim, batch)
                    if chunk.checkpoint is not None:
                        pending_checkpoint = seal_partition_checkpoint(
                            self.key, claim.run_id, claim.partition_id, chunk.checkpoint)
                        self.store.save_partition_checkpoint(claim, pending_checkpoint)
                    if chunk.complete:
                        final_chunk = chunk
            if final_chunk is None:
                raise ValueError("sap_partition_outcome_incomplete")
            if self.store.run_control(claim.run_id) is not None:
                self.store.release_partition(claim)
                return
            self.store.finish_partition(
                claim, status="committed", checkpoint_sealed=pending_checkpoint,
                coverage=final_chunk.coverage or {},
                consistency={"consistent": True, "consistency_id": consistency_id},
                table_profile=final_chunk.table_profile)
            self._settle_partition_plan(claim, ref, context)
        except LeaseLost:
            log.info("partition given up: claim lost", extra={"partition_id": claim.partition_id})
        except _Deferral as deferral:
            if claim.deferrals < MAX_DEFERRALS:
                self.store.defer_partition(claim, "throttled", deferral.until_ms)
            else:
                self._fail_partition(claim, "partition_attempts_exhausted")
        except SourceError as exc:
            until = context.budget.deferred_until if context is not None else None
            if exc.code.endswith("_throttled") and until is not None \
                    and claim.deferrals < MAX_DEFERRALS:
                self.store.defer_partition(claim, exc.code, until)
            else:
                self._fail_partition(claim, exc.code)
        except ValueError as exc:
            code = str(exc)
            if not code.startswith("sap_partition_"):
                code = "sap_partition_plan_invalid"
            self._fail_partition(claim, code)
        except (LedgerError, StoreError) as exc:
            if exc.code in {"ledger_partition_ref_unreadable",
                            "ledger_partition_checkpoint_unreadable"}:
                self._fail_partition(claim, exc.code)
            elif exc.code.startswith("partition_"):
                self._fail_partition(claim, "sap_partition_outcome_incomplete")
            else:
                raise
        except Exception as exc:  # noqa: BLE001
            if isinstance(exc, sa.exc.DBAPIError) and (
                    isinstance(exc, sa.exc.OperationalError) or exc.connection_invalidated):
                raise
            log.warning("ledger_partition_crashed %s", type(exc).__name__,
                        extra={"partition_id": claim.partition_id})
        finally:
            beat.stop.set()
            beat.join(timeout=5)

    def _fail_partition(self, claim: PartitionClaim, code: str) -> None:
        try:
            self.store.finish_partition(claim, status="failed", checkpoint_sealed=None,
                                        coverage={"complete": False},
                                        consistency={"consistent": False})
        except LeaseLost:
            return
        counts = self.store.partition_counts(claim.run_id, claim.object_key,
                                            claim.plan_version)
        if counts.get("ready", 0) == 0 and counts.get("claimed", 0) == 0:
            plan_error = ("partition_attempts_exhausted" if code == "partition_attempts_exhausted"
                          else "partition_incomplete")
            try:
                self.store.fail_partition_plan(claim.lease, claim.object_key,
                                               claim.plan_version, plan_error)
            except StoreError as exc:
                if exc.code != "partition_incomplete":
                    raise

    def _settle_partition_plan(self, claim: PartitionClaim, ref: Any,
                               context: _RunContext) -> None:
        if self.store.run_control(claim.run_id) is not None:
            return
        counts = self.store.partition_counts(claim.run_id, claim.object_key,
                                            claim.plan_version)
        if counts.get("failed", 0) and not counts.get("ready", 0) \
                and not counts.get("claimed", 0):
            self.store.fail_partition_plan(claim.lease, claim.object_key,
                                           claim.plan_version, "partition_incomplete")
            return
        if counts.get("committed", 0) != counts.get("expected", -1):
            return
        tier = self.store.partition_tier(claim.lease, claim.object_key, claim.plan_version)
        locator = mask_locator(ref.locator, self.keyring.fingerprint)
        metadata = {**ref.metadata, "snapshot_consistent": True}
        asset = AssetRecord(locator, ref.digest, context.config_hash, "full", tier, metadata)
        try:
            self.store.publish_partition_plan(claim.lease, claim.object_key,
                                              claim.plan_version, asset)
        except StoreError as exc:
            if exc.code == "partition_plan_inconsistent":
                error_code = "partition_inconsistent"
            elif exc.code == "partition_plan_incomplete":
                error_code = "partition_incomplete"
            else:
                error_code = "partition_publication_failed"
            self.store.fail_partition_plan(claim.lease, claim.object_key,
                                          claim.plan_version, error_code)
