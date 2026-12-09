"""Persistent store: sources, run leases, runs, assets, findings, the alert
outbox, and upload scans for the UI (scans, scan_files, occurrences, review
decisions, approvals, redaction runs, worker heartbeats). SQLAlchemy Core on
SQLite (single server) or Postgres (Kubernetes).

This module owns every write. Callers never build SQL for these tables.

Lease (one row per source; compare-and-set, identical on both engines):

    free/stale --acquire: generation += 1, holder = run--> held(g)
    held(g) --heartbeat(g) / fenced write(g)--> held(g)
    held(g) --release(g)--> free
    held(g) --heartbeat older than stale_after--> next acquire marks run abandoned
    any write with generation != current --> LeaseLost (writer must stop)

Alert event (outbox, at-least-once):

    pending --claim(token, now)--> claimed --ack(token)--> sent
    claimed --release(token)--> pending (attempts + 1)
    claimed --record_delivery(token, key)--> claimed (delivered_to + key; a retry
        skips that destination)
    claimed, claimed_at older than claim_ttl --> claimable again (new token)
    claimed --ack(token, "suppressed")--> suppressed (nothing left to report)

SQLite: WAL, busy_timeout on every connection, and BEGIN IMMEDIATE so writers
queue instead of failing mid-transaction. Never hold a transaction across an
external call (webhook): claim, send and ack are separate short transactions.
Times are integer milliseconds since the epoch (UTC) on both engines.
"""

import contextlib
import hashlib
import json
import logging
import re
import time
import uuid
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

import sqlalchemy as sa
from sqlalchemy import event

from ..audit.keys import IDENTITY_COLUMNS
from ..extract.core import UPLOAD_MAX_BYTES, UPLOAD_MAX_FILES
from ..jobs.schedule import next_after
from ..resolution.columns import classify_column_counts, column_of, merge_column_profiles
from ..resolution.resolve import BY_COLUMN, NEEDS_PERSON, _settled
from ..schema import Anchor, Fingerprint, RecordIdentity, StoredFinding

# gap T33: provenance of a finding kept by default because it needs review.
NEEDS_REVIEW = "default:needs_review"


IN_CHUNK = 400  # web W135: ids per IN (...), well under SQLite's bound on parameters
# gap T119 (infra R22): rows per INSERT or UPDATE of one object's findings; the statements
# share the object's one transaction, so it is still written whole or not at all
FINDINGS_BATCH = 1000


def _chunks(ids: list[str]) -> list[list[str]]:
    return [ids[i:i + IN_CHUNK] for i in range(0, len(ids), IN_CHUNK)]


def kept_because() -> Any:
    """web W14 (PRD R6): where an approval item's decision came from, as Scan Results names a
    Keep: "occurrence" (a reviewer dismissed that finding), "rule" (its data type is report
    only) or "review" (kept because nobody confirmed it, gap T33). None otherwise."""
    provenance = approval_items.c.provenance
    return sa.case((provenance == NEEDS_REVIEW, "review"), (provenance == "occurrence", "occurrence"),
                   (provenance.like("rule:%"), "rule"), else_=None)

log = logging.getLogger(__name__)
metadata = sa.MetaData()

sources = sa.Table(
    "sources", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("name", sa.String(200), nullable=False, unique=True),
    sa.Column("kind", sa.String(50), nullable=False),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
)

def _stamped(before: dict[str, Any] | None, schedule: dict[str, Any] | None,
             now: int) -> dict[str, Any] | None:
    """web W93: a schedule with when it was saved: kept from before when it is unchanged, so
    saving a source again does not move its next scan."""
    if schedule is None:
        return None
    plain = {key: value for key, value in schedule.items() if key != "set_ms"}
    if before is not None and {k: v for k, v in before.items() if k != "set_ms"} == plain:
        return {**plain, "set_ms": before.get("set_ms", now)}
    return {**plain, "set_ms": now}


# gap T112: a source's data class (scale plan §3): how often its data changes and how costly it
# is to read, kept apart from the risk tier. Sources due at once are read hot first, then warm,
# then cold; within a class, those whose earlier reads found the higher risk tier first; then the
# most overdue. An archive source is never due on its own: it is read only when someone asks.
DATA_CLASSES = ("hot", "warm", "cold", "archive")
DEFAULT_DATA_CLASS = "warm"
RISK_ORDER = ("RESTRICTED", "CONFIDENTIAL", "NAME_BASED_CANDIDATE", "UNDETERMINED")  # jobs.TIER_ORDER


def admission_key(data_class: str | None, tier: str | None, due_ms: int,
                  name: str) -> tuple[int, int, int, str]:
    """gap T112: the order due sources are read in (lowest first). A source never read has no
    tier and comes after those that have one."""
    chosen = data_class or DEFAULT_DATA_CLASS
    return (DATA_CLASSES.index(chosen) if chosen in DATA_CLASSES else 1,
            RISK_ORDER.index(tier) if tier in RISK_ORDER else len(RISK_ORDER), due_ms, name)


def scheduled_due_ms(row: dict[str, Any], last_started_ms: int | None) -> int | None:
    """When a saved source is next due on its own (not asked for), or None. web W93: a schedule
    gives the next scan after its last scan or attempt (or after it was saved, before any): a
    past one is due now, so a scan missed while nothing ran happens once. Without one, the older
    interval counts from the last scan (web W23). Switched off, or an archive source: never."""
    if row["schedule_off_ms"] is not None or row.get("data_class") == "archive":  # gap T112
        return None
    last = max(last_started_ms or 0, row["last_attempt_ms"] or 0)
    schedule = row.get("schedule")
    if schedule:
        return next_after(schedule, max(last, int(schedule.get("set_ms") or row["created_ms"])))
    if row["interval_minutes"] is None:
        return None
    return int(last or row["created_ms"]) + int(row["interval_minutes"]) * 60_000


# web W92: a running run whose lease heartbeat is older than this has no worker behind it (the
# worker's STALE_AFTER_MS and the scheduler's default PII_LEASE_STALE_SECONDS are both 120 s)
STALE_RUN_MS = 120_000


def _worker_gone(lease: Any, run_id: str, now: int, stale_after_ms: int) -> bool:
    """web W92: no live worker holds this run: the lease moved on, or its heartbeat is stale."""
    return (lease is None or lease.holder_run_id != run_id or lease.heartbeat_ms is None
            or now - lease.heartbeat_ms > stale_after_ms)


def new_by_label(stored: list[StoredFinding] | None,
                 new_keys: set[tuple[str, str, str]]) -> dict[str, int]:
    """gap T122: an object's new findings by "entity|internal label", for a ledger run's alerts
    (run_job counts the same from _scan_asset's new findings)."""
    counts: dict[str, int] = {}
    seen: set[tuple[str, str, str]] = set()
    for item in stored or []:
        key = (item.structural_path, item.entity,
               item.fingerprint.digest if item.fingerprint is not None else "")
        if key in new_keys and key not in seen:
            seen.add(key)
            label = f"{item.entity}|{item.internal_label}"
            counts[label] = counts.get(label, 0) + 1
    return counts


class _TaskRows:
    """gap T114: a run's tasks, read a block at a time each time they are gone through (the run's
    summary, then its alerts), never all held at once: a run may hold millions."""

    def __init__(self, conn: sa.Connection, run_id: str):
        self._conn, self._run_id = conn, run_id

    def __iter__(self) -> Iterator[Any]:
        query = (sa.select(tasks.c.kind, tasks.c.status, tasks.c.error_code, tasks.c.outcome,
                           tasks.c.locator)
                 .where(tasks.c.run_id == self._run_id).order_by(tasks.c.created_ms, tasks.c.id)
                 .execution_options(yield_per=1000))
        yield from self._conn.execute(query)


def _ledger_summary(found: Iterable[Any], versions: Any) -> dict[str, Any]:
    """A ledger run's summary from its tasks, counted as run_job counts objects; tasks a Stop
    cancelled are counted apart, never as failures (gap T118)."""
    counts: dict[str, int] = {}
    failures: dict[str, int] = {}
    connector: dict[str, int] = {}  # gap T134: the connector's counters, as run_job's summary
    new = exceeding = total = 0
    for task in found:
        total += 1
        for key, n in ((task.outcome or {}).get("connector") or {}).items():
            connector[key] = connector.get(key, 0) + int(n)
        if task.kind != "read":
            continue
        if task.status == "cancelled":
            counts["cancelled"] = counts.get("cancelled", 0) + 1
            continue
        if task.status != "done":  # failed or dead: the object was not read
            code = task.error_code or "task_failed"
            failures[code] = failures.get(code, 0) + 1
            counts["failed"] = counts.get("failed", 0) + 1
            continue
        outcome = task.outcome or {"result": "scanned"}
        counts[outcome["result"]] = counts.get(outcome["result"], 0) + 1
        if outcome.get("failure"):
            failures[outcome["failure"]] = failures.get(outcome["failure"], 0) + 1
        new += int(outcome.get("new", 0))
        exceeding += bool(outcome.get("exceeds_retention"))
    ledger_versions = (versions or {}).get("ledger", {})
    summary: dict[str, Any] = {"assets": counts, "failures": failures, "new_findings": new,
                               "connector": connector,
                               "full_rescan": bool(ledger_versions.get("full_rescan", False)),
                               "ledger": {"tasks": total}}
    if ledger_versions.get("retention"):  # gap T123: as run_job's summary says it
        summary["retention"] = {"assets_exceeding": exceeding}
    return summary


_SAP_TELEMETRY_COUNTERS = frozenset({
    "http_requests", "http_failures", "throttled_retries", "auth_renewals",
    "cursor_expired_restarts", "provider_budget_wait_ms", "provider_budget_deferrals",
    "throttle_retry_wait_ms",
})


def _sap_run_telemetry(kind: str | None, summary: Any) -> dict[str, int] | None:
    """Expose only safe integer telemetry for SAP scan history, never the connector summary."""
    # HANA is represented by the shared SQL source kind; its connector adds these counters
    # only after it confirms the HANA dialect.
    if kind not in {"s4hana", "successfactors", "sap_rfc", "hana", "sql"}:
        return None
    connector = summary.get("connector") if isinstance(summary, dict) else None
    if not isinstance(connector, dict):
        return None
    counters = {key: value for key, value in connector.items()
                if key in _SAP_TELEMETRY_COUNTERS and isinstance(value, int)
                and not isinstance(value, bool)}
    return counters or None


leases = sa.Table(
    "leases", metadata,
    sa.Column("source_id", sa.String(36), sa.ForeignKey("sources.id"), primary_key=True),
    sa.Column("generation", sa.BigInteger, nullable=False),
    sa.Column("holder_run_id", sa.String(36), nullable=True),
    sa.Column("heartbeat_ms", sa.BigInteger, nullable=True),
)

runs = sa.Table(
    "runs", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("source_id", sa.String(36), sa.ForeignKey("sources.id"), nullable=False),
    sa.Column("status", sa.String(20), nullable=False),
    sa.Column("lease_generation", sa.BigInteger, nullable=True),
    sa.Column("started_ms", sa.BigInteger, nullable=False),
    sa.Column("finished_ms", sa.BigInteger, nullable=True),
    sa.Column("job_snapshot", sa.JSON, nullable=False),
    sa.Column("versions", sa.JSON, nullable=False),
    sa.Column("summary", sa.JSON, nullable=True),
    sa.Column("error_code", sa.String(100), nullable=True),
    sa.Column("kind", sa.String(20), nullable=True),  # "changes", or NULL for a full run
    # web W41 (migration 0025): progress as the run goes, who asked for it, and a reviewer's
    # Pause or Stop, read by the runner between files.
    # migration 0045 (gap T141, infra R33): 64-bit counts, past 2**31 objects in a campaign
    sa.Column("assets_total", sa.BigInteger, nullable=True),
    sa.Column("assets_done", sa.BigInteger, nullable=True),
    sa.Column("findings_found", sa.BigInteger, nullable=True),
    sa.Column("started_by", sa.String(200), nullable=True),
    sa.Column("control", sa.String(20), nullable=True),  # "pause" | "stop", while running
    sa.Column("control_by", sa.String(200), nullable=True),
    sa.Column("control_ms", sa.BigInteger, nullable=True),
    sa.Index("ix_runs_source_started", "source_id", "started_ms"),
)

# gap T114 (migration 0039): the task ledger, PostgreSQL only. A run's work as tasks that workers
# claim (FOR UPDATE SKIP LOCKED), each claim a new generation; a commit is fenced on it and on the
# run's source lease. ref_sealed is the raw object reference (jobs/tasks.py, PII_LEDGER_KEY_FILE);
# object_key a keyed digest of its locator; locator the masked one, for display only.
tasks = sa.Table(
    "tasks", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id"), nullable=False),
    sa.Column("kind", sa.String(20), nullable=False),  # discover | read
    sa.Column("object_key", sa.String(64), nullable=False),
    sa.Column("locator", sa.String(2000), nullable=True),
    sa.Column("ref_sealed", sa.LargeBinary, nullable=True),
    sa.Column("status", sa.String(20), nullable=False),  # ready claimed done failed dead cancelled
    sa.Column("generation", sa.BigInteger, nullable=False),
    sa.Column("claimed_by", sa.String(200), nullable=True),
    sa.Column("heartbeat_ms", sa.BigInteger, nullable=True),
    sa.Column("attempts", sa.Integer, nullable=False),
    sa.Column("not_before_ms", sa.BigInteger, nullable=False),
    sa.Column("error_code", sa.String(100), nullable=True),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
    sa.Column("finished_ms", sa.BigInteger, nullable=True),
    # migration 0040: what became of a read task's object (result, failure, found, new), for the
    # run's summary when its last task ends
    sa.Column("outcome", sa.JSON, nullable=True),
    # migration 0041 (gap T117): times the task waited for a throttled provider, apart from
    # its attempts
    sa.Column("deferrals", sa.Integer, nullable=False, server_default="0"),
    sa.UniqueConstraint("run_id", "object_key", name="uq_tasks_run_object"),
    sa.Index("ix_tasks_status_run", "status", "run_id", "not_before_ms"),
    # migration 0046 (gap T114): the ready tasks in claim order, a partial index
    sa.Index("ix_tasks_ready_order", "created_ms", "id",
             postgresql_where=sa.text("status = 'ready'"),
             sqlite_where=sa.text("status = 'ready'")),
)

# SAP/provider partition plans are admitted separately from asset tasks. A partition is still
# scoped to one logical asset; it does not receive its own asset locator or publish findings.
# Provider references/checkpoints are sealed by the caller, while these rows retain only opaque
# IDs, execution state and coverage/consistency summaries.
partition_plans = sa.Table(
    "partition_plans", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id"), nullable=False),
    sa.Column("object_key", sa.String(64), nullable=False),
    sa.Column("plan_version", sa.String(100), nullable=False),
    sa.Column("locator", sa.String(2000), nullable=False),
    sa.Column("expected_parts", sa.Integer, nullable=False),
    sa.Column("plan_digest", sa.String(64), nullable=False),
    sa.Column("publication_status", sa.String(20), nullable=False,
              server_default="pending"),
    sa.Column("publication_error", sa.String(100), nullable=True),
    sa.Column("asset_id", sa.String(36), nullable=True),
    sa.Column("published_ms", sa.BigInteger, nullable=True),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
    sa.UniqueConstraint("run_id", "object_key", "plan_version",
                        name="uq_partition_plan_identity"),
)

partition_manifests = sa.Table(
    "partition_manifests", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("plan_id", sa.String(36), sa.ForeignKey("partition_plans.id"), nullable=False),
    sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id"), nullable=False),
    sa.Column("object_key", sa.String(64), nullable=False),
    sa.Column("plan_version", sa.String(100), nullable=False),
    sa.Column("partition_id", sa.String(64), nullable=False),
    sa.Column("ref_sealed", sa.LargeBinary, nullable=False),
    sa.Column("checkpoint_sealed", sa.LargeBinary, nullable=True),
    sa.Column("status", sa.String(20), nullable=False),
    sa.Column("generation", sa.BigInteger, nullable=False),
    sa.Column("attempts", sa.Integer, nullable=False),
    sa.Column("not_before_ms", sa.BigInteger, nullable=False, server_default="0"),
    sa.Column("deferrals", sa.Integer, nullable=False, server_default="0"),
    sa.Column("claimed_by", sa.String(200), nullable=True),
    sa.Column("heartbeat_ms", sa.BigInteger, nullable=True),
    sa.Column("coverage", sa.JSON, nullable=True),
    sa.Column("consistency", sa.JSON, nullable=True),
    sa.Column("table_profile", sa.JSON, nullable=True),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
    sa.Column("finished_ms", sa.BigInteger, nullable=True),
    sa.UniqueConstraint("run_id", "object_key", "plan_version", "partition_id",
                        name="uq_partition_manifest_identity"),
    sa.Index("ix_partition_manifests_ready", "created_ms", "id",
             postgresql_where=sa.text("status = 'ready'"),
             sqlite_where=sa.text("status = 'ready'")),
    sa.Index("ix_partition_manifests_asset", "run_id", "object_key", "plan_version"),
)

# Provisional classifier outcomes are invisible to the existing finding/review APIs until a
# generation publisher reconciles and promotes them. Only the fields persisted in `findings`
# are staged: normalized values are represented by their keyed digest, never by source values.
partition_findings = sa.Table(
    "partition_findings", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("manifest_id", sa.String(36), sa.ForeignKey("partition_manifests.id"),
              nullable=False),
    sa.Column("structural_path", sa.String(1000), nullable=False),
    sa.Column("column_name", sa.String(1000), nullable=True),
    sa.Column("entity", sa.String(100), nullable=False),
    sa.Column("normalization_version", sa.String(20), nullable=False),
    sa.Column("value_digest", sa.String(64), nullable=False),
    sa.Column("key_id", sa.String(32), nullable=False),
    sa.Column("record_identity_key_id", sa.String(32), nullable=False,
              server_default=""),
    sa.Column("record_identity_digest", sa.String(64), nullable=False,
              server_default=""),
    sa.Column("detectors", sa.JSON, nullable=False),
    sa.Column("internal_label", sa.String(30), nullable=False),
    sa.Column("validation", sa.String(100), nullable=False),
    sa.Column("score", sa.Float, nullable=True),
    sa.UniqueConstraint("manifest_id", "structural_path", "entity", "normalization_version",
                        "value_digest", "record_identity_digest",
                        name="uq_partition_finding_identity"),
    sa.Index("ix_partition_findings_manifest", "manifest_id", "column_name", "entity"),
)

partition_finding_segments = sa.Table(
    "partition_finding_segments", metadata,
    sa.Column("finding_id", sa.String(36), sa.ForeignKey("partition_findings.id"),
              primary_key=True),
    sa.Column("segment_id", sa.String(200), primary_key=True),
    sa.Column("validation", sa.String(100), nullable=False),
    sa.Index("ix_partition_finding_segments_segment", "segment_id"),
)

# gap T117 (migration 0041): a SaaS provider's budget, shared by every worker: until when the
# provider and tenant asked to be left alone, and the requests of the current minute against a
# source's optional limit. The scope is kept as a digest only.
provider_budgets = sa.Table(
    "provider_budgets", metadata,
    sa.Column("scope", sa.String(64), primary_key=True),
    sa.Column("blocked_until_ms", sa.BigInteger, nullable=False),
    sa.Column("window_ms", sa.BigInteger, nullable=False),
    sa.Column("window_count", sa.Integer, nullable=False),
)

# gap T117 (migration 0047): short-lived permits for work against a shared provider. A lease is
# renewed while the source connection is checked out and expires after worker death.
provider_slots = sa.Table(
    "provider_slots", metadata,
    sa.Column("token", sa.String(36), primary_key=True),
    sa.Column("scope", sa.String(64), nullable=False),
    sa.Column("expires_ms", sa.BigInteger, nullable=False),
    sa.Index("ix_provider_slots_scope_expiry", "scope", "expires_ms"),
)

# gap T117 S9b (migration 0042): a rotating OAuth credential shared by one ledger run's workers,
# sealed under PII_LEDGER_KEY_FILE (jobs/credentials.py); removed when the run ends.
run_credentials = sa.Table(
    "run_credentials", metadata,
    sa.Column("identity", sa.String(64), primary_key=True),
    sa.Column("run_id", sa.String(36), nullable=False, index=True),
    sa.Column("version", sa.Integer, nullable=False),
    sa.Column("access_sealed", sa.LargeBinary, nullable=True),
    sa.Column("access_expires_ms", sa.BigInteger, nullable=False),
    sa.Column("refresh_sealed", sa.LargeBinary, nullable=True),
    sa.Column("updated_ms", sa.BigInteger, nullable=False),
)

assets = sa.Table(
    "assets", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("source_id", sa.String(36), sa.ForeignKey("sources.id"), nullable=False),
    # Masked locator: detected personal data in paths is replaced before storage.
    sa.Column("locator", sa.String(2000), nullable=False),
    sa.Column("asset_digest", sa.String(200), nullable=True),
    sa.Column("scan_config_hash", sa.String(64), nullable=True),
    sa.Column("coverage", sa.String(200), nullable=False),
    sa.Column("tier", sa.String(30), nullable=False),
    sa.Column("asset_metadata", sa.JSON, nullable=False),
    sa.Column("last_scanned_run_id", sa.String(36), nullable=True),
    sa.Column("last_seen_run_id", sa.String(36), nullable=False),
    # gap T117 S9c (migration 0043): the changes run whose change feed reported the asset deleted
    # or moved out of the scanned folder; it no longer counts as listed. Cleared when it is
    # recorded again.
    sa.Column("removed_run_id", sa.String(36), nullable=True),
    sa.UniqueConstraint("source_id", "locator", name="uq_assets_source_locator"),
)

# gap T117 S9c (migration 0043): a source's change checkpoint (store.change_checkpoint)
change_checkpoints = sa.Table(
    "change_checkpoints", metadata,
    sa.Column("source_id", sa.String(36), sa.ForeignKey("sources.id"), primary_key=True),
    sa.Column("state", sa.JSON, nullable=False),
    sa.Column("run_id", sa.String(36), nullable=False),
    sa.Column("updated_ms", sa.BigInteger, nullable=False),
)

# gap T131 (migration 0044): a scheduled source's Overview figures, kept when a run of it ends and
# when a reviewer's mark changes them (the user's choice: recomputed then, not per commit)
source_summaries = sa.Table(
    "source_summaries", metadata,
    sa.Column("source_id", sa.String(36), sa.ForeignKey("sources.id"), primary_key=True),
    sa.Column("assets_scanned", sa.BigInteger, nullable=False),  # migration 0045 (gap T141)
    sa.Column("findings", sa.JSON, nullable=False),
    sa.Column("first_seen", sa.JSON, nullable=False),
    sa.Column("computed_ms", sa.BigInteger, nullable=False),
)

findings = sa.Table(
    "findings", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("asset_id", sa.String(36), sa.ForeignKey("assets.id"), nullable=False),
    sa.Column("structural_path", sa.String(1000), nullable=False),
    sa.Column("entity", sa.String(100), nullable=False),
    sa.Column("normalization_version", sa.String(20), nullable=False),
    sa.Column("value_digest", sa.String(64), nullable=False),
    sa.Column("key_id", sa.String(32), nullable=False),
    sa.Column("record_identity_key_id", sa.String(32), nullable=False,
              server_default=""),
    sa.Column("record_identity_digest", sa.String(64), nullable=False,
              server_default=""),
    sa.Column("detectors", sa.JSON, nullable=False),
    sa.Column("internal_label", sa.String(30), nullable=False),
    sa.Column("validation", sa.String(100), nullable=False),
    sa.Column("first_seen_run_id", sa.String(36), nullable=False),
    sa.Column("last_seen_run_id", sa.String(36), nullable=False),
    # gap T48: the highest score of the value's occurrences in the latest read (0016)
    sa.Column("score", sa.Float, nullable=True),
    sa.UniqueConstraint(*IDENTITY_COLUMNS, name="uq_findings_identity"),
    sa.Index("ix_findings_asset", "asset_id"),
    sa.Index("ix_findings_digest", "value_digest", "entity"),
    sa.Index("ix_findings_first_seen", "first_seen_run_id"),
)

alert_events = sa.Table(
    "alert_events", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id"), nullable=False),
    sa.Column("kind", sa.String(50), nullable=False),
    sa.Column("payload", sa.JSON, nullable=False),
    sa.Column("status", sa.String(20), nullable=False),
    sa.Column("attempts", sa.Integer, nullable=False),
    sa.Column("claim_token", sa.String(36), nullable=True),
    sa.Column("claimed_ms", sa.BigInteger, nullable=True),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
    sa.Column("sent_ms", sa.BigInteger, nullable=True),
    sa.Column("delivered_to", sa.JSON, nullable=True),  # destination keys that accepted it
    sa.Index("ix_alert_events_status", "status", "created_ms"),
)

# A reviewer's "false positive" mark on one finding (E5). Keyed by the finding
# row, which is never deleted and keeps its id when a retired-key digest is
# rewritten to the active key, so a suppression follows its value across key
# rotation. It is read when an alert is composed and in the report; it never
# changes what is detected or an asset's tier.
suppressions = sa.Table(
    "suppressions", metadata,
    sa.Column("finding_id", sa.String(36), sa.ForeignKey("findings.id"), primary_key=True),
    # Free text typed by the reviewer: returned by the API only, never logged.
    sa.Column("reason", sa.String(500), nullable=False),
    sa.Column("actor", sa.String(200), nullable=False),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
    # web W121: the element review whose rejection made this mark (its undo lifts only these)
    sa.Column("element_review_id", sa.String(36), nullable=True),
)

# Every suppression set or lifted, with who and when.
suppression_events = sa.Table(
    "suppression_events", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("finding_id", sa.String(36), sa.ForeignKey("findings.id"), nullable=False),
    sa.Column("action", sa.String(10), nullable=False),  # suppress | lift
    sa.Column("reason", sa.String(500), nullable=True),
    sa.Column("actor", sa.String(200), nullable=False),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
    sa.Index("ix_suppression_events_finding", "finding_id", "created_ms"),
)

# Custom data types (PRD C2): a named pattern added from Configure Detection.
# definition is a dictionary.Entry (entity, pattern, label_regex, validator,
# window). A scan copies the definitions it uses into its own configuration.
custom_types = sa.Table(
    "custom_types", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("entity", sa.String(50), nullable=False, unique=True),
    sa.Column("name", sa.String(60), nullable=False),
    sa.Column("description", sa.String(200), nullable=False),
    sa.Column("definition", sa.JSON, nullable=False),
    sa.Column("created_by", sa.String(200), nullable=False),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
    # web W50: edited in place; who last changed it and when (null until then)
    sa.Column("updated_by", sa.String(200), nullable=True),
    sa.Column("updated_ms", sa.BigInteger, nullable=True),
)

# Saved policies (PRD C8): a named selection of data types and settings.
# config is what Configure Detection and Redaction Style hold: pack (where the
# selection started), data_types, mode, style, style_options, overrides.
policies = sa.Table(
    "policies", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("name", sa.String(100), nullable=False, unique=True),
    sa.Column("config", sa.JSON, nullable=False),
    sa.Column("created_by", sa.String(200), nullable=False),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
    sa.Column("updated_by", sa.String(200), nullable=True),  # web W50
    sa.Column("updated_ms", sa.BigInteger, nullable=True),
)

# Browser sessions. token_hash is the SHA-256 of the cookie's token; the token
# is never stored. csrf is the value the browser must send back on every write.
sessions = sa.Table(
    "sessions", metadata,
    sa.Column("token_hash", sa.String(64), primary_key=True),
    sa.Column("actor", sa.String(200), nullable=False),
    sa.Column("csrf", sa.String(64), nullable=False),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
    sa.Column("expires_ms", sa.BigInteger, nullable=False),
    sa.Column("key_digest", sa.String(64), nullable=True),  # the signing-in key's SHA-256
)

# Every data-subject lookup: who asked about which data type, and how many
# findings matched. Never the value or its fingerprint.
lookup_events = sa.Table(
    "lookup_events", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("actor", sa.String(200), nullable=False),
    sa.Column("entity", sa.String(100), nullable=False),
    sa.Column("matches", sa.Integer, nullable=False),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
)

# --- upload scans (UI) -------------------------------------------------------------
# A scan owns one source of kind "upload"; its detection and redaction runs take that
# source's lease, so they exclude each other through the existing fencing.
# No table below stores a detected value: occurrences hold positions only.

scans = sa.Table(
    "scans", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("source_id", sa.String(36), sa.ForeignKey("sources.id"), nullable=False,
              unique=True),
    sa.Column("name", sa.String(200), nullable=False),
    # draft | queued | running | pausing | stopping | paused | completed | stopped | failed
    sa.Column("state", sa.String(20), nullable=False),
    # Pending control request the worker acts on between files (web K2, K3): pause | stop,
    # or stop_now (STOP_NOW: a system stop, which ends the file in hand at once)
    sa.Column("control", sa.String(10), nullable=True),
    # Detection + style configuration, read and written whole (pack provenance inside).
    sa.Column("config", sa.JSON, nullable=False),
    sa.Column("config_hash", sa.String(64), nullable=False),
    sa.Column("created_by", sa.String(200), nullable=False),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
    sa.Column("started_ms", sa.BigInteger, nullable=True),
    sa.Column("finished_ms", sa.BigInteger, nullable=True),
    # PRD P3, P8 (web W5, migration 0019): time spent scanning, without pauses. A worker's
    # segment starts when it takes the scan and is added in when it lets the scan go.
    sa.Column("active_ms", sa.BigInteger, nullable=False, server_default="0"),
    sa.Column("segment_started_ms", sa.BigInteger, nullable=True),
    sa.Column("current_run_id", sa.String(36), sa.ForeignKey("runs.id"), nullable=True),
    sa.Column("files_total", sa.Integer, nullable=False),
    # present | deleting | deleted | expired — uploaded originals and redacted outputs
    sa.Column("files_state", sa.String(20), nullable=False),
    sa.Column("expires_ms", sa.BigInteger, nullable=False),
    sa.Column("error_code", sa.String(100), nullable=True),
    # When the files were deleted, and the results counts saved just before, so
    # Scan Results keeps its counts afterwards (ui design 2D: "counts stay").
    sa.Column("files_deleted_ms", sa.BigInteger, nullable=True),
    sa.Column("results_snapshot", sa.JSON, nullable=True),
    sa.Index("ix_scans_state_created", "state", "created_ms"),
)

# PRD S7, V7 (web W4, migration 0018): every start, pause, resume, stop and rescan, with who
# and when, and how each request ended. actor is None when the scan itself changed state
# (the worker finished a file and paused, stopped, completed or failed). No values.
SCAN_EVENTS = ("started", "pause_requested", "paused", "resumed", "stop_requested", "stopped",
               "cancelled", "completed", "failed", "rescan", "rescan_remaining",
               "original_viewed",  # web W33 (K6, K20): who saw a file's original text, and when
               "values_viewed",  # web W95: who saw a page with its found values, and when
               "redaction_style_set", "files_deleted",  # review of PR #9: who chose, who deleted
               "file_retried",  # web W16 (PRD P9): who scanned a failed file again
               # web W13 (PRD R5): who saw or downloaded the per-value Redacted Log
               "redacted_log_viewed", "redacted_log_exported",
               "auto_stopped",  # web W17 (PRD S6): stopped after the pause limit
               "receipt_viewed")  # web W55: who opened or downloaded a redacted copy's receipt
scan_events = sa.Table(
    "scan_events", metadata,
    # Insertion order: two events in the same millisecond keep the order they happened in.
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("scan_id", sa.String(36), sa.ForeignKey("scans.id"), nullable=False),
    sa.Column("action", sa.String(30), nullable=False),
    sa.Column("actor", sa.String(200), nullable=True),
    sa.Column("at_ms", sa.BigInteger, nullable=False),
    sa.Index("ix_scan_events_scan", "scan_id", "at_ms"),
)

scan_files = sa.Table(
    "scan_files", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("scan_id", sa.String(36), sa.ForeignKey("scans.id"), nullable=False),
    sa.Column("asset_id", sa.String(36), sa.ForeignKey("assets.id"), nullable=True),
    # Run whose results are current for this file (None until first scanned).
    sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id"), nullable=True),
    # Upload name with detected personal data masked (connectors.mask_locator).
    sa.Column("display_name", sa.String(1000), nullable=False),
    sa.Column("ordinal", sa.Integer, nullable=False),
    sa.Column("extension", sa.String(20), nullable=False),
    sa.Column("size_bytes", sa.BigInteger, nullable=False),
    # SHA-256 of the plaintext upload: identity for approvals, never a value.
    sa.Column("content_sha256", sa.String(64), nullable=False),
    # Opaque key of the encrypted original under the data directory.
    sa.Column("storage_key", sa.String(200), nullable=False),
    # queued | extracting | reading_image | detecting | done | failed | not_scanned
    sa.Column("stage", sa.String(20), nullable=False),
    # scanned | partly_scanned | not_scanned | failed
    sa.Column("coverage", sa.String(20), nullable=True),
    sa.Column("coverage_reasons", sa.JSON, nullable=False),
    sa.Column("error_code", sa.String(100), nullable=True),
    sa.Column("findings_count", sa.Integer, nullable=False),
    # Parts a redacted copy will drop because extraction doesn't cover them
    # (ui eng D15, design 3B), e.g. ["2 comments"]; recorded at scan time.
    sa.Column("removals", sa.JSON, nullable=True),
    # Images and PDFs: {locus: storage.segment_digest} of the text the scan read,
    # checked by the redaction writers (None for other types and older scans).
    sa.Column("segment_digests", sa.JSON, nullable=True),
    sa.Column("started_ms", sa.BigInteger, nullable=True),
    sa.Column("finished_ms", sa.BigInteger, nullable=True),
    # web W16 (migration 0026): how far through the file the scan has got, while it runs:
    # pages (a PDF's pages, an image's frames) or bytes (a large text file). Counts only.
    sa.Column("progress_done", sa.BigInteger, nullable=True),
    sa.Column("progress_total", sa.BigInteger, nullable=True),
    sa.Column("progress_unit", sa.String(10), nullable=True),
    sa.Column("members", sa.JSON, nullable=True),  # web W19: an archive's members
    sa.UniqueConstraint("scan_id", "ordinal", name="uq_scan_files_ordinal"),
)

occurrences = sa.Table(
    "occurrences", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id"), nullable=False),
    sa.Column("scan_file_id", sa.String(36), sa.ForeignKey("scan_files.id"), nullable=False),
    sa.Column("finding_id", sa.String(36), sa.ForeignKey("findings.id"), nullable=False),
    # Canonical source coordinates: anchor path without any chunk range, and
    # offsets from the start of that locus (chunk start already added).
    sa.Column("locus", sa.String(1000), nullable=False),
    sa.Column("locus_start", sa.Integer, nullable=False),
    sa.Column("locus_end", sa.Integer, nullable=False),
    # Where the span sits in the extracted segment, for masking on request.
    sa.Column("segment_id", sa.String(100), nullable=False),
    sa.Column("segment_start", sa.Integer, nullable=False),
    sa.Column("segment_end", sa.Integer, nullable=False),
    sa.Column("entity", sa.String(100), nullable=False),
    sa.Column("detectors", sa.JSON, nullable=False),
    sa.Column("validation", sa.String(100), nullable=False),
    # web K8 (migration 0017): the value's shape, every character masked (audit/shape.py).
    # NULL for occurrences stored before it.
    sa.Column("shape", sa.String(80), nullable=True),
    # Per-occurrence review decision; None means the type rule or default applies.
    sa.Column("decision", sa.String(10), nullable=True),  # redact | keep
    sa.Column("decision_style", sa.String(20), nullable=True),
    sa.Column("decision_reason", sa.String(500), nullable=True),
    sa.Column("decided_by", sa.String(200), nullable=True),
    sa.Column("decided_ms", sa.BigInteger, nullable=True),
    sa.UniqueConstraint("run_id", "scan_file_id", "locus", "locus_start", "locus_end",
                        "entity", name="uq_occurrences_identity"),
    sa.Index("ix_occurrences_file_entity", "scan_file_id", "entity"),
)

type_decisions = sa.Table(
    "type_decisions", metadata,
    sa.Column("scan_id", sa.String(36), sa.ForeignKey("scans.id"), primary_key=True),
    sa.Column("entity", sa.String(100), primary_key=True),
    sa.Column("decision", sa.String(10), nullable=False),  # redact | keep
    sa.Column("style", sa.String(20), nullable=True),
    # Required when decision is keep (ui eng D27).
    sa.Column("reason", sa.String(500), nullable=True),
    sa.Column("decided_by", sa.String(200), nullable=False),
    sa.Column("decided_ms", sa.BigInteger, nullable=False),
    sa.CheckConstraint("decision <> 'keep' OR reason IS NOT NULL",
                       name="ck_type_decisions_keep_reason"),
)

# Every review decision set or cleared, with who and when (decided 2026-11-14):
# the audit trail for changes that don't reach an approval. occurrence_id is not
# a foreign key, so the trail survives Delete Scan Files Now (which drops
# occurrences). Values are never stored: only the entity, decision and reason.
decision_events = sa.Table(
    "decision_events", metadata,
    # Increasing: the order of changes, even several within one millisecond.
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("scan_id", sa.String(36), sa.ForeignKey("scans.id"), nullable=False),
    sa.Column("kind", sa.String(10), nullable=False),  # type | finding
    sa.Column("entity", sa.String(100), nullable=False),
    sa.Column("occurrence_id", sa.String(36), nullable=True),
    sa.Column("action", sa.String(10), nullable=False),  # set | cleared
    sa.Column("decision", sa.String(10), nullable=True),
    sa.Column("style", sa.String(20), nullable=True),
    sa.Column("reason", sa.String(500), nullable=True),
    sa.Column("actor", sa.String(200), nullable=False),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
    sa.Index("ix_decision_events_scan_created", "scan_id", "created_ms"),
)

approvals = sa.Table(
    "approvals", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("scan_id", sa.String(36), sa.ForeignKey("scans.id"), nullable=False),
    sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id"), nullable=False),
    sa.Column("approved_by", sa.String(200), nullable=False),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
    # One hash per dimension so a stale check can name what changed.
    sa.Column("occurrences_hash", sa.String(64), nullable=False),
    sa.Column("config_hash", sa.String(64), nullable=False),
    sa.Column("style_hash", sa.String(64), nullable=False),
    sa.Column("sources_hash", sa.String(64), nullable=False),
    # Per-file parts removed beyond the masks (ui design 3B), read whole.
    sa.Column("removal_inventory", sa.JSON, nullable=False),
    # The scan's style options when approved (redact.StyleOptions); None = defaults.
    sa.Column("style_options", sa.JSON, nullable=True),
    sa.Index("ix_approvals_scan_created", "scan_id", "created_ms"),
)

approval_items = sa.Table(
    "approval_items", metadata,
    sa.Column("approval_id", sa.String(36), sa.ForeignKey("approvals.id"), primary_key=True),
    sa.Column("occurrence_id", sa.String(36), sa.ForeignKey("occurrences.id"),
              primary_key=True),
    sa.Column("decision", sa.String(10), nullable=False),  # redact | keep
    sa.Column("style", sa.String(20), nullable=True),
    sa.Column("reason", sa.String(500), nullable=True),
    # occurrence | rule:<ENTITY> | default | default:needs_review
    sa.Column("provenance", sa.String(120), nullable=False),
    # The value's number within its data type, for numbered labels (PRD X6).
    sa.Column("label_number", sa.Integer, nullable=True),
    # finish_delete removes items by occurrence; the primary key leads with approval_id.
    sa.Index("ix_approval_items_occurrence", "occurrence_id"),
)

redaction_runs = sa.Table(
    "redaction_runs", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("scan_id", sa.String(36), sa.ForeignKey("scans.id"), nullable=False),
    sa.Column("approval_id", sa.String(36), sa.ForeignKey("approvals.id"), nullable=False,
              unique=True),
    # queued | running | completed | failed | superseded
    sa.Column("state", sa.String(20), nullable=False),
    sa.Column("lease_generation", sa.BigInteger, nullable=True),
    sa.Column("heartbeat_ms", sa.BigInteger, nullable=True),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
    sa.Column("started_ms", sa.BigInteger, nullable=True),
    sa.Column("finished_ms", sa.BigInteger, nullable=True),
    sa.Column("error_code", sa.String(100), nullable=True),
    # web W55 (migration 0032): the versions that ran the verifying re-scan, set at each claim
    sa.Column("versions", sa.JSON, nullable=True),
    sa.Index("ix_redaction_runs_scan_created", "scan_id", "created_ms"),
)

redaction_files = sa.Table(
    "redaction_files", metadata,
    sa.Column("run_id", sa.String(36), sa.ForeignKey("redaction_runs.id"), primary_key=True),
    sa.Column("scan_file_id", sa.String(36), sa.ForeignKey("scan_files.id"), primary_key=True),
    # queued | running | verified | not_redacted | failed
    sa.Column("status", sa.String(20), nullable=False),
    sa.Column("reason_code", sa.String(100), nullable=True),
    # migration 0054 (gap T146): which check refused the copy, a fixed code beside reason_code
    # (pdf_kept_text_under_box...); never a value or a name
    sa.Column("reason_detail", sa.String(60), nullable=True),
    sa.Column("output_key", sa.String(200), nullable=True),
    sa.Column("finished_ms", sa.BigInteger, nullable=True),
    # web W14 (PRD R7, migration 0028): what the re-scan of the copy still found: a list of
    # {code, entity, locus, count}, never a value. None when nothing was left (or not re-scanned).
    sa.Column("residuals", sa.JSON, nullable=True),
    # web W55 (migration 0032): {entity: count} frozen when the file is recorded: written for a
    # verified copy, approved otherwise. Kept when the scan's files (and approval items) go.
    sa.Column("counts", sa.JSON, nullable=True),
)

# web W21 (migration 0020): generated reports, kept whole. Counts, masked names and fixed
# codes only; never a value.
reports = sa.Table(
    "reports", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("kind", sa.String(20), nullable=False),
    sa.Column("title", sa.String(300), nullable=False),
    sa.Column("params", sa.JSON, nullable=False),
    sa.Column("format", sa.String(10), nullable=False),
    sa.Column("rows", sa.Integer, nullable=False),
    sa.Column("size_bytes", sa.Integer, nullable=False),
    sa.Column("content", sa.Text, nullable=False),
    sa.Column("created_by", sa.String(200), nullable=False),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
    sa.Index("ix_reports_created", "created_ms"),
)

# gap T59 (migration 0021): folder sources chosen in the web UI, read in place by the upload
# worker. Their runs and findings are under `sources` (kind fs), as any job's are.
# web W24 (migration 0023): since then a source saved in the UI of any kind: `settings` is
# its job source without secrets, `credentials` its secrets encrypted under the source key
# (jobs/saved.py). root is a folder source's folder, None for the other kinds.
folder_sources = sa.Table(
    "folder_sources", metadata,
    sa.Column("name", sa.String(100), primary_key=True),
    sa.Column("root", sa.Text, nullable=True),
    sa.Column("interval_minutes", sa.Integer, nullable=True),
    sa.Column("created_by", sa.String(200), nullable=False),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
    sa.Column("requested_by", sa.String(200), nullable=True),
    sa.Column("requested_ms", sa.BigInteger, nullable=True),
    sa.Column("last_attempt_ms", sa.BigInteger, nullable=True),
    sa.Column("kind", sa.String(20), nullable=False, server_default="fs"),
    sa.Column("settings", sa.JSON, nullable=True),
    sa.Column("credentials", sa.LargeBinary, nullable=True),
    sa.Column("credentials_set_by", sa.String(200), nullable=True),
    sa.Column("credentials_set_ms", sa.BigInteger, nullable=True),
    # web W23 (migration 0031): its schedule switched off (Scan Now still runs it)
    sa.Column("schedule_off_by", sa.String(200), nullable=True),
    sa.Column("schedule_off_ms", sa.BigInteger, nullable=True),
    # web W93 (migration 0034): a scan schedule (jobs/schedule.py) with when it was saved
    sa.Column("schedule", sa.JSON, nullable=True),
    # web W113 (migration 0035): choices for the requested scan only (jobs.ScanOptions)
    sa.Column("request_options", sa.JSON, nullable=True),
    # gap T112 (migration 0038): hot, warm, cold or archive (DATA_CLASSES); NULL is warm
    sa.Column("data_class", sa.String(10), nullable=True),
)

# gap sap R18: a permanent name-keyed fence prevents deleted source definitions (including
# job-file sources and sources which have not run yet) from being re-created or scanned.
source_revocations = sa.Table(
    "source_revocations", metadata,
    sa.Column("name", sa.String(100), primary_key=True),
    sa.Column("kind", sa.String(20), nullable=False),
    sa.Column("revoked_ms", sa.BigInteger, nullable=False),
    sa.Column("revoked_by", sa.String(200), nullable=False),
    sa.Column("source_id", sa.String(36), nullable=True),
    sa.Index("ix_source_revocations_source_id", "source_id"),
)

# web W23 (migration 0031): a source a job file defines, recorded by the scheduler that runs it
# (`privacy-scan serve`): the schedule's timing fields only (SCHEDULE_FIELDS), when the
# scheduler last looked, and a Scan Now waiting for it. The job file stays the source of truth.
job_sources = sa.Table(
    "job_sources", metadata,
    sa.Column("source_id", sa.String(36), sa.ForeignKey("sources.id"), primary_key=True),
    sa.Column("schedule", sa.JSON, nullable=False),
    sa.Column("seen_ms", sa.BigInteger, nullable=False),
    sa.Column("requested_by", sa.String(200), nullable=True),
    sa.Column("requested_ms", sa.BigInteger, nullable=True),
)

# web W24: who created, changed, tested, ran or deleted a saved source, and the outcome's
# fixed code; never a setting's value or a credential.
source_events = sa.Table(
    "source_events", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("name", sa.String(100), nullable=False),
    sa.Column("kind", sa.String(20), nullable=False),
    sa.Column("action", sa.String(30), nullable=False),
    sa.Column("outcome", sa.String(80), nullable=True),
    sa.Column("actor", sa.String(200), nullable=False),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
    sa.Index("ix_source_events_name", "name", "created_ms"),
)

# web W61 (migration 0033): who answers for a scheduled source, set by an admin. Keyed by the
# source's name so it can be set before the first run creates the sources row; free text (a
# name, team or role), shown and exported, never logged. Each change is also a source event.
source_owners = sa.Table(
    "source_owners", metadata,
    sa.Column("name", sa.String(200), primary_key=True),
    sa.Column("owner", sa.String(200), nullable=False),
    sa.Column("set_by", sa.String(200), nullable=False),
    sa.Column("set_ms", sa.BigInteger, nullable=False),
)
OWNER_MAX = 200

# web W119 (migration 0036): business context. An application is a named group of sources with
# its organization, department and owner; a source belongs to at most one, and has its hosting
# and data residency. Free text, shown and exported, never logged; each change a source event
# (an application's under kind "application").
applications = sa.Table(
    "applications", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("name", sa.String(200), nullable=False, unique=True),
    sa.Column("organization", sa.String(200), nullable=True),
    sa.Column("department", sa.String(200), nullable=True),
    sa.Column("owner", sa.String(200), nullable=True),
    sa.Column("set_by", sa.String(200), nullable=False),
    sa.Column("set_ms", sa.BigInteger, nullable=False),
)
source_context = sa.Table(
    "source_context", metadata,
    sa.Column("name", sa.String(200), primary_key=True),
    sa.Column("application_id", sa.String(36), nullable=True),
    sa.Column("hosting", sa.String(20), nullable=True),
    sa.Column("residency", sa.String(100), nullable=True),
    sa.Column("set_by", sa.String(200), nullable=False),
    sa.Column("set_ms", sa.BigInteger, nullable=False),
)
HOSTINGS = ("on_prem", "cloud", "this_computer")

# web W121: a reviewer's decision on a data element of a connected source's object (a column or
# field path, or a data type within a file), and every decision in a history.
element_reviews = sa.Table(
    "element_reviews", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("source_id", sa.String(36), sa.ForeignKey("sources.id"), nullable=False),
    sa.Column("object_key", sa.String(300), nullable=False),
    sa.Column("structural_path", sa.String(1000), nullable=False),
    sa.Column("entity", sa.String(100), nullable=False),
    sa.Column("decision", sa.String(20), nullable=False),  # confirmed | rejected
    sa.Column("reason", sa.String(500), nullable=True),  # typed by the reviewer: never logged
    sa.Column("actor", sa.String(200), nullable=False),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
    sa.UniqueConstraint("source_id", "object_key", "structural_path", "entity",
                        name="uq_element_reviews_element"),
)
element_review_events = sa.Table(
    "element_review_events", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("source_id", sa.String(36), sa.ForeignKey("sources.id"), nullable=False),
    sa.Column("object_key", sa.String(300), nullable=False),
    sa.Column("structural_path", sa.String(1000), nullable=False),
    sa.Column("entity", sa.String(100), nullable=False),
    sa.Column("decision", sa.String(20), nullable=False),  # confirmed | rejected | none
    sa.Column("reason", sa.String(500), nullable=True),
    sa.Column("actor", sa.String(200), nullable=False),
    sa.Column("created_ms", sa.BigInteger, nullable=False),
)
ELEMENT_DECISIONS = ("confirmed", "rejected", "none")
RESIDENCY_MAX = 100

# web W62: coverage values that mean every value that could hold a finding was read (a table
# whose binary columns were skipped counts: its findings come from text columns, all read).
# jobs/diff.complete_read and the inventory's SQL both use this one tuple.
# gap T144: a log with every whole line read; the line still being written is read next time
COMPLETE_COVERAGES = ("full", "partial:binary_columns_skipped", "partial:log_line_incomplete")

# web W7 (migration 0024): a file still streaming into a draft scan. Renewed as its bytes
# arrive; one not renewed for UPLOAD_RESERVATION_TTL_MS is abandoned and counts for nothing.
# web W20 (migration 0030): a file sent in pieces is one too, with its object's key and its
# masked name; quiet, it holds nothing, but it can be resumed for UPLOAD_SESSION_TTL_MS.
upload_reservations = sa.Table(
    "upload_reservations", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("scan_id", sa.String(36), nullable=False),
    sa.Column("size_bytes", sa.BigInteger, nullable=False),
    sa.Column("touched_ms", sa.BigInteger, nullable=False),
    sa.Column("storage_key", sa.String(80), nullable=True),
    sa.Column("display_name", sa.String(1000), nullable=True),
    sa.Column("extension", sa.String(20), nullable=True),
    sa.Index("ix_upload_reservations_scan", "scan_id"),
)
UPLOAD_RESERVATION_TTL_MS = 120_000  # an upload silent this long is given up
UPLOAD_SESSION_TTL_MS = 3_600_000  # web W20: a file sent in pieces can be resumed this long

workers = sa.Table(
    "workers", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("started_ms", sa.BigInteger, nullable=False),
    sa.Column("heartbeat_ms", sa.BigInteger, nullable=False),
)

MIGRATIONS = Path(__file__).parent / "migrations"


class StoreError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class ApprovalStale(StoreError):
    """The scan changed since the preview; `dimensions` names what changed."""

    def __init__(self, dimensions: list[str]):
        super().__init__("approval_stale")
        self.dimensions = dimensions


# gap T114, T115: a finding's last_seen_run_id when only an attempt of a read in parts that was
# begun again saw it (no run has this id; it is never current)
RESTARTED_READ = "restarted-read"


def _task_rows(run_id: str, items: list[dict[str, Any]], now: int) -> list[dict[str, Any]]:
    """New ready ledger tasks' rows (gap T114): each item's id, kind, object_key and optionally
    locator (masked) and ref_sealed."""
    return [{"id": item["id"], "run_id": run_id, "kind": item["kind"],
             "object_key": item["object_key"], "locator": item.get("locator"),
             "ref_sealed": item.get("ref_sealed"), "status": "ready", "generation": 0,
             "attempts": 0, "not_before_ms": 0, "created_ms": now} for item in items]


class LeaseLost(StoreError):
    """This run no longer holds its source's lease. It must stop writing."""

    def __init__(self) -> None:
        super().__init__("lease_lost")


@dataclass(frozen=True)
class Lease:
    source_id: str
    run_id: str
    generation: int


class CredentialHold:
    """gap T117 S9b: a locked run credential row and what the holder writes back."""

    def __init__(self, row: Any):
        self.row = row
        self.new: tuple[bytes, int, bytes | None] | None = None


@dataclass(frozen=True)
class TaskClaim:
    """gap T114: one claimed task: what a worker needs to read it and to commit under its fence."""
    task_id: str
    run_id: str
    kind: str
    generation: int
    lease: Lease  # the run's source lease, checked (and renewed) by every commit
    ref_sealed: bytes | None
    locator: str | None
    deferrals: int = 0  # gap T117: times it waited for a throttled provider


@dataclass(frozen=True)
class PartitionClaim:
    """One provider partition lease. Results remain provisional until a later publisher."""
    partition_id: str
    manifest_id: str
    object_key: str
    plan_version: str
    generation: int
    lease: Lease
    ref_sealed: bytes
    checkpoint_sealed: bytes | None
    deferrals: int = 0

    @property
    def run_id(self) -> str:
        return self.lease.run_id


TASK_STATUSES = ("ready", "claimed", "done", "failed", "dead", "cancelled")  # gap T118: cancelled by a Stop


@dataclass(frozen=True)
class AssetRecord:
    locator: str
    asset_digest: str | None
    scan_config_hash: str | None
    coverage: str
    tier: str
    metadata: dict[str, Any]


@dataclass(frozen=True)
class ClaimedEvent:
    id: str
    token: str
    kind: str
    payload: dict[str, Any]
    attempts: int
    delivered: tuple[str, ...] = ()  # destinations that already accepted it


def _now_ms() -> int:
    return int(time.time() * 1000)


def _alembic_config(url: str) -> Any:
    from alembic.config import Config

    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


READ_ONLY = "pii_read_only"  # connection execution option, set by Store._read


def _configure_sqlite(engine: sa.Engine, busy_timeout_ms: int) -> None:
    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection: Any, _record: Any) -> None:
        dbapi_connection.isolation_level = None  # SQLAlchemy emits BEGIN below
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    @event.listens_for(engine, "begin")
    def _on_begin(connection: Any) -> None:
        # Writes take the write lock up front (no deferred-upgrade SQLITE_BUSY).
        # Reads (Store._read) use a plain BEGIN: under WAL they see the last
        # commit and never wait for a writer, so the API answers while the
        # worker saves a large batch.
        read = connection.get_execution_options().get(READ_ONLY)
        connection.exec_driver_sql("BEGIN" if read else "BEGIN IMMEDIATE")


def create_store_engine(url: str, busy_timeout_ms: int = 10_000) -> sa.Engine:
    if not url:
        raise StoreError("store_url_missing")
    try:
        backend = sa.engine.make_url(url).get_backend_name()
    except sa.exc.ArgumentError:
        raise StoreError("store_url_invalid") from None
    if backend not in ("sqlite", "postgresql"):
        raise StoreError("store_engine_unsupported")
    # paths and masked locators never in an error's text (stderr, logs)
    engine = sa.create_engine(url, pool_pre_ping=True, hide_parameters=True)
    if backend == "sqlite":
        _configure_sqlite(engine, busy_timeout_ms)
    return engine


def migrate(url: str, revision: str = "head") -> str:
    """Bring the schema to a revision, the latest by default (run before API/runner start).
    Redesign E-O1: an older revision rolls the schema back (`privacy-scan migrate --to`), so a
    release can be reverted without the app refusing to start. Returns the revision reached;
    an unknown revision is migration_revision_unknown."""
    engine = create_store_engine(url)
    sqlite = engine.dialect.name == "sqlite"
    try:
        with engine.connect() as connection:
            if sqlite:
                # A batch migration rebuilds a table (copy, DROP, rename); with foreign keys on, the
                # DROP of a table other rows refer to fails, so a store holding runs could not
                # migrate. The pragma takes effect only outside a transaction; every reference is
                # checked before the migration commits (gap T141).
                connection.connection.driver_connection.execute(  # type: ignore[union-attr]
                    "PRAGMA foreign_keys=OFF")
            try:
                with connection.begin():
                    target = _migrate_in(connection, url, revision)
                    if sqlite and connection.exec_driver_sql(
                            "PRAGMA foreign_key_check").first() is not None:
                        raise StoreError("migration_foreign_keys_broken")
            finally:
                if sqlite:
                    connection.connection.driver_connection.execute(  # type: ignore[union-attr]
                        "PRAGMA foreign_keys=ON")
        return target
    finally:
        engine.dispose()


def _migrate_in(connection: sa.Connection, url: str, revision: str) -> str:
    from alembic import command
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from alembic.util import CommandError

    config = _alembic_config(url)
    config.attributes["connection"] = connection
    script = ScriptDirectory.from_config(config)
    target = script.get_current_head() if revision == "head" else revision
    try:
        if target is None or script.get_revision(target) is None:
            raise StoreError("migration_revision_unknown")
    except CommandError:
        raise StoreError("migration_revision_unknown") from None
    current = MigrationContext.configure(connection).get_current_revision()
    older = current is not None and target != current and target in {
        r.revision for r in script.walk_revisions(base="base", head=current)}
    if older:
        command.downgrade(config, target)
    else:
        command.upgrade(config, target)
    return target


def _head_revision() -> str:
    from alembic.script import ScriptDirectory

    head = ScriptDirectory.from_config(_alembic_config("sqlite://")).get_current_head()
    if head is None:
        raise StoreError("migrations_missing")
    return head


def _fingerprint(item: StoredFinding) -> Fingerprint:
    """A stored finding always has one (gap T50b: stated, where it was assumed)."""
    if item.fingerprint is None:
        raise StoreError("finding_without_fingerprint")
    return item.fingerprint


def _finding_key(item: StoredFinding) -> tuple[str, str, str, str, str]:
    """A finding's identity within an asset (the findings table's dedupe key)."""
    fp = _fingerprint(item)
    record_digest = item.record_identity.digest if item.record_identity is not None else ""
    return (item.structural_path, item.entity, fp.normalization_version, fp.digest,
            record_digest)


_CHUNK_ANCHOR = re.compile(r"^(?P<locus>.+/chars)/(?P<start>\d+)-(?P<end>\d+)$")


# Coverage reasons are {code, locus, detail}: locus names a part of the file
# (pdf/page/3) or is None for the whole file. coverage: scanned | partial
# (Partly Scanned, ui eng D25) | failed | not_scanned.
STOPPED_REASON = {"code": "scan_stopped", "locus": None, "detail": None}
# States in which a worker holds the scan (web K3 adds stopping).
IN_FLIGHT = ("running", "pausing", "stopping")
FILE_IN_FLIGHT = ("extracting", "reading_image", "detecting")


def _half_up(x: float) -> int:
    """Rounds as JavaScript's Math.round does (halves up), not as round() does."""
    return int(x + 0.5) if x >= 0 else -int(-x + 0.5)


def read_percent(files_read: int, files: int, bytes_read: float, bytes_total: int) -> int:
    """web W10, W98 (PRD P1): percent of the data read, as the scan page counts it
    (web/src/pages/ScanProgress.tsx progressPercent, kept the same): by bytes, or by files
    when every file is empty; 100 only when every file was read, so a stopped scan's
    unscanned files keep it under."""
    if not bytes_total:
        return files_read * 100 // files if files else 0
    if files_read == files:
        return 100
    return min(int(bytes_read * 100 // bytes_total), 99)
# The control flag of a stop by the system (the retention sweep): the worker ends the file
# in hand at once rather than finishing it, as it does for a person's stop (web K23).
STOP_NOW = "stop_now"
# A scan whose worker stopped this many times (heartbeat went stale or the lease
# was lost) is failed, not tried again: the same error would recur forever.
MAX_SCAN_ATTEMPTS = 3
RECOVERY_LIMIT_REASON = {"code": "scan_recovery_limit", "locus": None, "detail": None}


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"))
                          .encode()).hexdigest()


def canonical_position(anchor_path: str, start: int, end: int) -> tuple[str, int, int]:
    """Source coordinates of a span. Chunked text (anchor ".../chars/<a>-<b>",
    extract.py) becomes offsets into the whole text, so overlapping chunks that
    found the same value give the same position; other anchors are unchanged."""
    match = _CHUNK_ANCHOR.match(anchor_path)
    if match is None:
        return anchor_path, start, end
    offset = int(match["start"])
    return match["locus"], offset + start, offset + end


# web W22: the job fields a source's schedule is shown from (nothing that names a place).
SCHEDULE_FIELDS = ("interval_minutes", "schedule_hint", "watch", "full_rescan_every")

# A run that read only the files a change watch named (gap C2). It lists
# nothing else, so it never counts as a listing of the source: assets it did
# not touch are not "no longer listed", and it does not count towards the
# periodic full rescan.
CHANGES_STATUSES = ("changes", "changes_partial")

def effective_style(decision: str, style: str | None, entity: str, config: dict[str, Any],
                    default_style: str) -> str | None:
    """The style a redacted finding is written with: its own decision's (a finding's or its
    type rule's), else its data type's in the scan configuration (`type_styles`: how a
    type is written, never whether it is redacted; web K22), else the default.
    None for a finding that is kept."""
    if decision == "keep":
        return None
    return style or (config.get("type_styles") or {}).get(entity) or default_style


DECISION_FIELDS = ("decision", "decision_style", "decision_reason", "decided_by", "decided_ms")


class Store:
    def __init__(self, url: str, clock: Callable[[], int] = _now_ms):
        self.engine = create_store_engine(url)
        self.clock = clock
        self._check_schema()

    def _read(self) -> sa.Connection:
        """A connection for reads only (never write through it)."""
        return self.engine.connect().execution_options(**{READ_ONLY: True})

    def close(self) -> None:
        self.engine.dispose()

    def _check_schema(self) -> None:
        from alembic.runtime.migration import MigrationContext

        try:
            with self._read() as connection:
                current = MigrationContext.configure(connection).get_current_revision()
        except sa.exc.OperationalError:
            raise StoreError("store_unavailable") from None
        if current is None:
            raise StoreError("store_not_migrated")
        if current != _head_revision():
            # Either the code is older than the schema or migrations are pending.
            raise StoreError("store_schema_version_mismatch")

    def schema_revision(self) -> str:
        """The actual applied database revision, recorded in every scheduled run manifest."""
        from alembic.runtime.migration import MigrationContext

        with self._read() as connection:
            current = MigrationContext.configure(connection).get_current_revision()
        if current is None:
            raise StoreError("store_not_migrated")
        return str(current)

    # --- sources and leases ------------------------------------------------------

    def ensure_source(self, name: str, kind: str) -> str:
        with self.engine.begin() as conn:
            if conn.execute(sa.select(source_revocations.c.name)
                            .where(source_revocations.c.name == name)).first():
                raise StoreError("source_revoked")
            row = conn.execute(
                sa.select(sources.c.id, sources.c.kind).where(sources.c.name == name)
            ).first()
            if row:
                if row.kind != kind:
                    raise StoreError("source_kind_changed")
                return str(row.id)
            source_id = str(uuid.uuid4())
            conn.execute(sources.insert().values(
                id=source_id, name=name, kind=kind, created_ms=self.clock()
            ))
            conn.execute(leases.insert().values(
                source_id=source_id, generation=0, holder_run_id=None, heartbeat_ms=None
            ))
            return source_id

    def start_run(
        self, source_id: str, job_snapshot: dict[str, Any], versions: dict[str, Any], stale_after_ms: int,
        kind: str | None = None, started_by: str | None = None,
        first_tasks: list[dict[str, Any]] | None = None,
    ) -> tuple[str, Lease | None]:
        """Create a run and try to take the source's lease. Returns (run_id,
        lease); lease is None when a live run holds it (run is skipped_locked).
        A stale holder's run is marked abandoned before the lease moves (running, or a paused
        ledger run, which can no longer resume), its ledger tasks cancelled. first_tasks: a
        ledger run's first tasks (its discovery), added in the same transaction, so a run is
        never left holding its source with no task (gap T114)."""
        now = self.clock()
        run_id = str(uuid.uuid4())
        with self.engine.begin() as conn:
            revoked = conn.execute(sa.select(source_revocations.c.name)
                                   .where(source_revocations.c.source_id == source_id)).first()
            if revoked:
                raise StoreError("source_revoked")
            current = conn.execute(
                sa.select(leases).where(leases.c.source_id == source_id)
            ).one()
            stale = (
                current.holder_run_id is not None
                and current.heartbeat_ms is not None
                and now - current.heartbeat_ms > stale_after_ms
            )
            free = current.holder_run_id is None

            if not (free or stale):
                conn.execute(runs.insert().values(
                    id=run_id, source_id=source_id, status="skipped_locked",
                    lease_generation=None, started_ms=now, finished_ms=now,
                    job_snapshot=job_snapshot, versions=versions, kind=kind,
                ))
                return run_id, None

            generation = current.generation + 1
            taken = conn.execute(
                leases.update()
                .where(leases.c.source_id == source_id)
                .where(leases.c.generation == current.generation)
                .values(generation=generation, holder_run_id=run_id, heartbeat_ms=now)
            ).rowcount
            if taken != 1:  # another starter won the compare-and-set
                conn.execute(runs.insert().values(
                    id=run_id, source_id=source_id, status="skipped_locked",
                    lease_generation=None, started_ms=now, finished_ms=now,
                    job_snapshot=job_snapshot, versions=versions, kind=kind,
                ))
                return run_id, None

            if stale:
                conn.execute(
                    runs.update()
                    .where(runs.c.id == current.holder_run_id)
                    .where(runs.c.status.in_(("running", "paused")))
                    .values(status="abandoned", finished_ms=now, error_code="heartbeat_stale")
                )
                # gap T114, T117 S9b: its tasks (and their sealed references) and its shared
                # credential go with it; the lease has already moved to this run
                self._cancel_ledger_tasks(conn, current.holder_run_id, source_id, now,
                                          "run_abandoned")
                self._keep_summaries(conn, [source_id])  # gap T131: what the abandoned run read
            conn.execute(runs.insert().values(
                id=run_id, source_id=source_id, status="running",
                lease_generation=generation, started_ms=now,
                job_snapshot=job_snapshot, versions=versions, kind=kind, started_by=started_by,
            ))
            if first_tasks:
                conn.execute(tasks.insert().values(_task_rows(run_id, first_tasks, now)))
            return run_id, Lease(source_id, run_id, generation)

    def _fence(self, conn: sa.Connection, lease: Lease) -> None:
        """Refresh the heartbeat only if this lease is still current. Runs inside
        every write transaction, so a superseded run can never commit."""
        updated = conn.execute(
            leases.update()
            .where(leases.c.source_id == lease.source_id)
            .where(leases.c.generation == lease.generation)
            .where(leases.c.holder_run_id == lease.run_id)
            .values(heartbeat_ms=self.clock())
        ).rowcount
        if updated != 1:
            raise LeaseLost()

    def heartbeat(self, lease: Lease) -> None:
        with self.engine.begin() as conn:
            self._fence(conn, lease)

    def finish_run(self, lease: Lease, status: str, summary: dict[str, Any],
                   error_code: str | None = None,
                   events: list[tuple[str, dict[str, Any]]] | None = None) -> None:
        """Close the run, enqueue its alert events and release the lease in one
        fenced transaction, so a run's alerts exist exactly when it finished."""
        with self.engine.begin() as conn:
            self._fence(conn, lease)
            for kind, payload in events or []:
                self._enqueue(conn, lease.run_id, kind, payload)
            conn.execute(
                runs.update().where(runs.c.id == lease.run_id).values(
                    status=status, finished_ms=self.clock(), summary=summary,
                    error_code=error_code,
                )
            )
            self._keep_summaries(conn, [lease.source_id])  # gap T131: the run's end
            conn.execute(
                leases.update()
                .where(leases.c.source_id == lease.source_id)
                .where(leases.c.generation == lease.generation)
                .values(holder_run_id=None, heartbeat_ms=None)
            )

    def mark_superseded(self, run_id: str) -> None:
        """Record that a run lost its lease. Writes only the run's own row. A run
        already marked abandoned by its successor becomes superseded: it resumed
        and stopped itself, which is the more precise final state."""
        with self.engine.begin() as conn:
            conn.execute(
                runs.update().where(runs.c.id == run_id)
                .where(runs.c.status.in_(("running", "abandoned")))
                .values(status="superseded", finished_ms=self.clock(), error_code="lease_lost")
            )

    # --- web W41: progress and controls on source runs ------------------------------

    # --- gap T114: the task ledger (PostgreSQL only) -----------------------------------------

    def require_ledger(self) -> None:
        """The ledger needs FOR UPDATE SKIP LOCKED: refused on SQLite, never run there without it."""
        if self.engine.dialect.name != "postgresql":
            raise StoreError("ledger_needs_postgres")

    def add_tasks(self, lease: Lease, items: list[dict[str, Any]],
                  claim: TaskClaim | None = None) -> int:
        """New ready tasks for the lease's run, fenced on it, and on the claim of the discovery
        adding them when given (a replaced discovery adds nothing; gap T114). Each item: id,
        kind, object_key and optionally locator (masked) and ref_sealed. A task whose object_key
        the run already has is left out (a repeated listing adds nothing). Returns how many were
        added."""
        self.require_ledger()
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        if not items:
            return 0
        now = self.clock()
        with self.engine.begin() as conn:
            if claim is not None:
                self._fence_task(conn, claim)
            else:
                self._fence(conn, lease)
            rows = _task_rows(lease.run_id, items, now)
            added = conn.execute(pg_insert(tasks).values(rows).on_conflict_do_nothing(
                constraint="uq_tasks_run_object").returning(tasks.c.id)).all()
        return len(added)  # rowcount is -1 for a many-row insert on psycopg

    def register_partitions(self, lease: Lease, object_key: str, plan_version: str,
                            locator: str,
                            items: list[dict[str, Any]]) -> int:
        """Atomically admit one complete opaque partition plan for a logical asset.

        Each item has a stable, opaque ``partition_id``, caller-sealed ``ref_sealed``, and
        ``ref_digest``: keyed digest of the canonical plaintext reference/descriptor. It is
        stable across randomized encryption nonces and is used only inside the plan digest.
        Repeating the same plan is idempotent; changing its membership or references under the
        same version is a conflict. A changed plan must use a new version.
        """
        self.require_ledger()
        if (len(object_key) != 64 or not plan_version or len(plan_version) > 100
                or not locator or len(locator) > 2000 or not items):
            raise StoreError("partition_manifest_invalid")
        ids = [item.get("partition_id") for item in items]
        if (any(not isinstance(value, str) or len(value) != 64 for value in ids)
                or len(set(ids)) != len(ids)
                or any(not isinstance(item.get("ref_sealed"), bytes)
                       or not item["ref_sealed"] or len(item["ref_sealed"]) > 1_048_576
                       or not isinstance(item.get("ref_digest"), str)
                       or len(item["ref_digest"]) != 64
                       or any(char not in "0123456789abcdef" for char in item["ref_digest"])
                       for item in items)):
            raise StoreError("partition_manifest_invalid")
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        canonical = [{"partition_id": item["partition_id"],
                      "ref_digest": item["ref_digest"]}
                     for item in sorted(items, key=lambda entry: entry["partition_id"])]
        plan_digest = hashlib.sha256(json.dumps(canonical, sort_keys=True,
                                                separators=(",", ":")).encode()).hexdigest()
        now = self.clock()
        with self.engine.begin() as conn:
            self._fence(conn, lease)
            plan_id = str(uuid.uuid4())
            inserted = conn.execute(pg_insert(partition_plans).values(
                id=plan_id, run_id=lease.run_id, object_key=object_key,
                plan_version=plan_version, locator=locator,
                expected_parts=len(items), plan_digest=plan_digest,
                created_ms=now,
            ).on_conflict_do_nothing(constraint="uq_partition_plan_identity")
                .returning(partition_plans.c.id)).scalar()
            if inserted is None:
                existing = conn.execute(sa.select(partition_plans.c.locator,
                                                   partition_plans.c.expected_parts,
                                                   partition_plans.c.plan_digest)
                    .where(partition_plans.c.run_id == lease.run_id)
                    .where(partition_plans.c.object_key == object_key)
                    .where(partition_plans.c.plan_version == plan_version)
                    .with_for_update()).one()
                if (existing.locator != locator or existing.expected_parts != len(items)
                        or existing.plan_digest != plan_digest):
                    raise StoreError("partition_manifest_conflict")
                return 0
            plan_id = str(inserted)
            conn.execute(partition_manifests.insert(), [{
                "id": str(uuid.uuid4()), "plan_id": plan_id, "run_id": lease.run_id,
                "object_key": object_key,
                "plan_version": plan_version, "partition_id": item["partition_id"],
                "ref_sealed": item["ref_sealed"], "checkpoint_sealed": None,
                "status": "ready", "generation": 0, "attempts": 0, "claimed_by": None,
                "not_before_ms": 0, "deferrals": 0,
                "heartbeat_ms": None, "coverage": None, "consistency": None,
                "created_ms": now, "finished_ms": None,
            } for item in items])
        return len(items)

    def claim_partitions(self, worker: str, limit: int = 1,
                         run_id: str | None = None) -> list[PartitionClaim]:
        """Claim ready partition descriptors with PostgreSQL row fencing.

        This only leases provider work. It does not commit findings or publish an asset; callers
        must keep outcomes provisional until the separate generation publisher is implemented.
        """
        self.require_ledger()
        now = self.clock()
        with self.engine.begin() as conn:
            query = (sa.select(
                partition_manifests.c.id, partition_manifests.c.run_id,
                partition_manifests.c.object_key, partition_manifests.c.plan_version,
                partition_manifests.c.partition_id, partition_manifests.c.generation,
                partition_manifests.c.ref_sealed, partition_manifests.c.checkpoint_sealed,
                partition_manifests.c.deferrals,
                runs.c.source_id, runs.c.lease_generation,
            ).join(runs, runs.c.id == partition_manifests.c.run_id)
                .where(partition_manifests.c.status == "ready")
                .where(partition_manifests.c.not_before_ms <= now)
                .where(runs.c.status == "running").where(runs.c.control.is_(None))
                .order_by(partition_manifests.c.created_ms, partition_manifests.c.id)
                .limit(limit).with_for_update(of=partition_manifests, skip_locked=True))
            if run_id is not None:
                query = query.where(partition_manifests.c.run_id == run_id)
            claims = []
            for row in conn.execute(query).all():
                conn.execute(partition_manifests.update()
                             .where(partition_manifests.c.id == row.id)
                             .values(status="claimed", generation=row.generation + 1,
                                     attempts=partition_manifests.c.attempts + 1,
                                     claimed_by=worker, heartbeat_ms=now))
                claims.append(PartitionClaim(
                    row.partition_id, row.id, row.object_key, row.plan_version,
                    int(row.generation) + 1,
                    Lease(row.source_id, row.run_id, int(row.lease_generation)),
                    bytes(row.ref_sealed),
                    bytes(row.checkpoint_sealed) if row.checkpoint_sealed is not None else None,
                    int(row.deferrals),
                ))
        return claims

    def _fence_partition(self, conn: sa.Connection, claim: PartitionClaim) -> None:
        updated = conn.execute(partition_manifests.update()
            .where(partition_manifests.c.id == claim.manifest_id)
            .where(partition_manifests.c.generation == claim.generation)
            .where(partition_manifests.c.status == "claimed")
            .values(heartbeat_ms=self.clock())).rowcount
        if updated != 1:
            raise LeaseLost()
        held = conn.execute(sa.select(leases.c.source_id)
            .where(leases.c.source_id == claim.lease.source_id)
            .where(leases.c.generation == claim.lease.generation)
            .where(leases.c.holder_run_id == claim.lease.run_id)
            .with_for_update(read=True)).scalar()
        if held is None:
            raise LeaseLost()

    def heartbeat_partition(self, claim: PartitionClaim) -> None:
        """Renew an in-flight provider partition lease."""
        self.require_ledger()
        with self.engine.begin() as conn:
            self._fence_partition(conn, claim)

    def save_partition_checkpoint(self, claim: PartitionClaim, checkpoint_sealed: bytes) -> None:
        """Commit an encrypted resumable cursor under the partition's current fence."""
        self.require_ledger()
        if not checkpoint_sealed or len(checkpoint_sealed) > 1_048_576:
            raise StoreError("partition_checkpoint_invalid")
        with self.engine.begin() as conn:
            self._fence_partition(conn, claim)
            conn.execute(partition_manifests.update()
                .where(partition_manifests.c.id == claim.manifest_id)
                .values(checkpoint_sealed=checkpoint_sealed))

    def defer_partition(self, claim: PartitionClaim, code: str, until_ms: int) -> None:
        """Honor a provider Retry-After without holding a worker or consuming an attempt."""
        self.require_ledger()
        if not code or len(code) > 100:
            raise StoreError("partition_defer_invalid")
        with self.engine.begin() as conn:
            self._fence_partition(conn, claim)
            conn.execute(partition_manifests.update()
                .where(partition_manifests.c.id == claim.manifest_id)
                .values(status="ready", attempts=sa.case(
                    (partition_manifests.c.attempts > 0, partition_manifests.c.attempts - 1),
                    else_=0), deferrals=partition_manifests.c.deferrals + 1,
                    not_before_ms=max(self.clock(), int(until_ms)), claimed_by=None,
                    heartbeat_ms=None, finished_ms=None))

    def release_partition(self, claim: PartitionClaim) -> None:
        """Return a cooperatively paused partition without changing its cursor or retries."""
        self.require_ledger()
        with self.engine.begin() as conn:
            self._fence_partition(conn, claim)
            conn.execute(partition_manifests.update()
                .where(partition_manifests.c.id == claim.manifest_id)
                .where(partition_manifests.c.generation == claim.generation)
                .values(status="ready", claimed_by=None, heartbeat_ms=None,
                        not_before_ms=self.clock(), finished_ms=None))

    def finish_partition(self, claim: PartitionClaim, *, status: str,
                         checkpoint_sealed: bytes | None,
                         coverage: dict[str, Any],
                         consistency: dict[str, Any],
                         table_profile: dict[str, dict[str, Any]] | None = None) -> None:
        """Persist a fenced partition outcome summary; never publishes its findings."""
        self.require_ledger()
        if status not in ("committed", "failed"):
            raise StoreError("partition_status_invalid")
        if (checkpoint_sealed is not None and len(checkpoint_sealed) > 1_048_576
                or not isinstance(coverage, dict) or not isinstance(consistency, dict)):
            raise StoreError("partition_summary_invalid")
        if table_profile is not None:
            try:
                table_profile = merge_column_profiles([table_profile])
            except (TypeError, ValueError):
                raise StoreError("partition_profile_invalid") from None
        with self.engine.begin() as conn:
            self._fence_partition(conn, claim)
            conn.execute(partition_manifests.update()
                .where(partition_manifests.c.id == claim.manifest_id)
                .values(status=status, checkpoint_sealed=checkpoint_sealed,
                        coverage=coverage, consistency=consistency,
                        table_profile=table_profile,
                        finished_ms=self.clock(), claimed_by=None))

    def stage_partition_findings(self, claim: PartitionClaim,
                                 stored: list[StoredFinding]) -> int:
        """Idempotently stage bounded findings under a live partition fence.

        The table has no public/API projection. The later asset-generation publisher is the only
        path that may promote these records into `findings` after all partitions and global table
        evidence have been reconciled.
        """
        self.require_ledger()
        if len(stored) > FINDINGS_BATCH:
            raise StoreError("partition_finding_batch_too_large")
        if any(item.validation == BY_COLUMN for item in stored):
            raise StoreError("partition_finding_has_local_column_prior")
        prepared: dict[tuple[str, str, str, str, str],
                       tuple[StoredFinding, set[str], float | None, str, dict[str, str]]] = {}
        for item in stored:
            fp = item.fingerprint
            if fp is None:
                raise StoreError("finding_without_fingerprint")
            if (len(item.segment_id) > 200 or len(item.structural_path) > 1000
                    or len(item.entity) > 100 or len(fp.normalization_version) > 20
                    or len(fp.digest) > 64 or len(fp.key_id) > 32
                    or len(item.internal_label) > 30 or len(item.validation) > 100):
                raise StoreError("partition_finding_invalid")
            key = _finding_key(item)
            current = prepared.get(key)
            if current is None:
                prepared[key] = (item, {item.detector}, item.score, item.validation,
                                 {item.segment_id: item.validation})
                continue
            kept, detectors, score, validation, segments = current
            detectors.add(item.detector)
            prior_segment_validation = segments.get(item.segment_id)
            if (prior_segment_validation is None or
                    (_settled(item.validation) and not _settled(prior_segment_validation))):
                segments[item.segment_id] = item.validation
            if item.score is not None:
                score = max(score or 0.0, item.score)
            if _settled(item.validation) and not _settled(validation):
                validation = item.validation
            prepared[key] = (kept, detectors, score, validation, segments)
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        with self.engine.begin() as conn:
            self._fence_partition(conn, claim)
            for (path, entity, normalization, digest, record_digest), (
                    item, detectors, score, validation, segments) in prepared.items():
                fp = item.fingerprint
                assert fp is not None
                record_identity = item.record_identity
                record_key_id = record_identity.key_id if record_identity is not None else ""
                where = (partition_findings.c.manifest_id == claim.manifest_id)
                for col, value in ((partition_findings.c.structural_path, path),
                                   (partition_findings.c.entity, entity),
                                   (partition_findings.c.normalization_version, normalization),
                                   (partition_findings.c.value_digest, digest),
                                   (partition_findings.c.record_identity_digest, record_digest)):
                    where = where & (col == value)
                existing = conn.execute(sa.select(partition_findings.c.id,
                                                   partition_findings.c.detectors,
                                                   partition_findings.c.score,
                                                   partition_findings.c.validation)
                    .where(where).with_for_update()).first()
                if existing is None:
                    finding_id = str(uuid.uuid4())
                    conn.execute(partition_findings.insert().values(
                        id=finding_id,
                        manifest_id=claim.manifest_id, structural_path=path, entity=entity,
                        column_name=column_of(item), normalization_version=normalization,
                        value_digest=digest, record_identity_key_id=record_key_id,
                        record_identity_digest=record_digest,
                        key_id=fp.key_id, detectors=sorted(detectors),
                        internal_label=item.internal_label, validation=validation, score=score))
                else:
                    finding_id = existing.id
                    prior_score = existing.score
                    if score is not None:
                        prior_score = max(prior_score or 0.0, score)
                    chosen_validation = (existing.validation if _settled(existing.validation)
                                         else validation)
                    conn.execute(partition_findings.update().where(where).values(
                        key_id=fp.key_id,
                        record_identity_key_id=record_key_id,
                        record_identity_digest=record_digest,
                        detectors=sorted(set(existing.detectors) | detectors),
                        internal_label=item.internal_label, validation=chosen_validation,
                        score=prior_score))
                conn.execute(pg_insert(partition_finding_segments).values([
                    {"finding_id": finding_id, "segment_id": segment,
                     "validation": segment_validation}
                    for segment, segment_validation in segments.items()
                ]).on_conflict_do_nothing())
                for segment, segment_validation in segments.items():
                    prior = conn.execute(sa.select(partition_finding_segments.c.validation)
                        .where(partition_finding_segments.c.finding_id == finding_id)
                        .where(partition_finding_segments.c.segment_id == segment)).scalar()
                    if prior is not None and _settled(segment_validation) and not _settled(prior):
                        conn.execute(partition_finding_segments.update()
                            .where(partition_finding_segments.c.finding_id == finding_id)
                            .where(partition_finding_segments.c.segment_id == segment)
                            .values(validation=segment_validation))
        return len(prepared)

    def partition_column_evidence(self, lease: Lease, object_key: str,
                                  plan_version: str) -> tuple[dict[str, dict[str, Any]],
                                                              dict[str, list[str]]]:
        """Reduce partition profiles and settled finding evidence with the single-table rules.

        Every partition must be committed with complete coverage and an actual per-partition
        profile. Findings are read as distinct manifest/segment observations, so duplicate field
        values do not inflate hit ratios. Locally column-resolved findings are excluded.
        """
        from collections import Counter

        with self.engine.begin() as conn:
            self._fence(conn, lease)
            plan = conn.execute(sa.select(partition_plans.c.id,
                                          partition_plans.c.expected_parts)
                .where(partition_plans.c.run_id == lease.run_id)
                .where(partition_plans.c.object_key == object_key)
                .where(partition_plans.c.plan_version == plan_version)).first()
            if plan is None:
                raise StoreError("partition_plan_missing")
            manifests = conn.execute(sa.select(partition_manifests.c.id,
                                                partition_manifests.c.status,
                                                partition_manifests.c.coverage,
                                                partition_manifests.c.consistency,
                                                partition_manifests.c.table_profile)
                .where(partition_manifests.c.run_id == lease.run_id)
                .where(partition_manifests.c.object_key == object_key)
                .where(partition_manifests.c.plan_version == plan_version)).all()
            if (len(manifests) != plan.expected_parts
                    or any(row.status != "committed" or not row.coverage
                           or row.coverage.get("complete") is not True
                           or not row.consistency
                           or row.consistency.get("consistent") is not True
                           or not row.consistency.get("consistency_id")
                           or row.table_profile is None for row in manifests)):
                raise StoreError("partition_plan_incomplete")
            if len({row.consistency["consistency_id"] for row in manifests}) != 1:
                raise StoreError("partition_plan_inconsistent")
            profile = merge_column_profiles(row.table_profile for row in manifests)
            evidence_query = (sa.select(partition_manifests.c.id,
                                        partition_findings.c.column_name,
                                        partition_findings.c.entity,
                                        partition_finding_segments.c.segment_id)
                .select_from(partition_manifests
                    .join(partition_findings,
                          partition_findings.c.manifest_id == partition_manifests.c.id)
                    .join(partition_finding_segments,
                          partition_finding_segments.c.finding_id == partition_findings.c.id))
                .where(partition_manifests.c.run_id == lease.run_id)
                .where(partition_manifests.c.object_key == object_key)
                .where(partition_manifests.c.plan_version == plan_version)
                .where(partition_findings.c.column_name.is_not(None))
                .where(partition_finding_segments.c.validation.not_like("%review%"))
                .where(partition_finding_segments.c.validation.not_like("%failed%"))
                .where(partition_finding_segments.c.validation != BY_COLUMN)
                .group_by(partition_manifests.c.id, partition_findings.c.column_name,
                          partition_findings.c.entity, partition_finding_segments.c.segment_id))
            counts: Counter[tuple[str, str]] = Counter()
            for row in conn.execute(evidence_query).yield_per(1000):
                counts[(row.column_name, row.entity)] += 1
            return profile, classify_column_counts(counts, profile)

    def apply_partition_column_prior(self, lease: Lease, object_key: str,
                                     plan_version: str) -> dict[str, list[str]]:
        """Apply globally reduced table priors to unresolved staged findings.

        Labels are computed from committed complete partition evidence, then applied to review
        outcomes in the same fenced plan generation. A column prior cannot seed itself: staged
        BY_COLUMN outcomes are rejected, and only independently settled segment evidence counts.
        """
        _, labels = self.partition_column_evidence(lease, object_key, plan_version)
        if not labels:
            return labels
        with self.engine.begin() as conn:
            self._fence(conn, lease)
            self._apply_partition_column_labels(conn, lease, object_key, plan_version, labels)
        return labels

    @staticmethod
    def _apply_partition_column_labels(conn: sa.Connection, lease: Lease, object_key: str,
                                       plan_version: str,
                                       labels: dict[str, list[str]]) -> None:
        for column, entities in labels.items():
            matching = (sa.select(partition_findings.c.id)
                .select_from(partition_findings.join(
                    partition_manifests,
                    partition_manifests.c.id == partition_findings.c.manifest_id))
                .where(partition_manifests.c.run_id == lease.run_id)
                .where(partition_manifests.c.object_key == object_key)
                .where(partition_manifests.c.plan_version == plan_version)
                .where(partition_findings.c.column_name == column)
                .where(partition_findings.c.entity.in_(entities)))
            conn.execute(partition_finding_segments.update()
                .where(partition_finding_segments.c.finding_id.in_(matching))
                .where(partition_finding_segments.c.validation.like("%review%"))
                .values(validation=BY_COLUMN))
            conn.execute(partition_findings.update()
                .where(partition_findings.c.id.in_(matching))
                .where(partition_findings.c.validation.like("%review%"))
                .values(validation=BY_COLUMN))

    def fail_partition_plan(self, lease: Lease, object_key: str, plan_version: str,
                            error_code: str) -> bool:
        """Settle a terminally incomplete plan without promoting provisional findings."""
        self.require_ledger()
        if error_code not in {"partition_attempts_exhausted", "partition_incomplete",
                              "partition_inconsistent", "partition_publication_failed"}:
            raise StoreError("partition_error_invalid")
        with self.engine.begin() as conn:
            self._fence(conn, lease)
            plan = conn.execute(sa.select(partition_plans.c.id,
                                          partition_plans.c.expected_parts,
                                          partition_plans.c.publication_status,
                                          partition_plans.c.publication_error)
                .where(partition_plans.c.run_id == lease.run_id)
                .where(partition_plans.c.object_key == object_key)
                .where(partition_plans.c.plan_version == plan_version)
                .with_for_update()).first()
            if plan is None:
                raise StoreError("partition_plan_missing")
            if plan.publication_status == "failed":
                if plan.publication_error != error_code:
                    raise StoreError("partition_plan_outcome_conflict")
                return False
            if plan.publication_status != "pending":
                raise StoreError("partition_plan_not_pending")
            manifests = conn.execute(sa.select(partition_manifests.c.status)
                .where(partition_manifests.c.run_id == lease.run_id)
                .where(partition_manifests.c.object_key == object_key)
                .where(partition_manifests.c.plan_version == plan_version)).all()
            if (len(manifests) != plan.expected_parts
                    or any(row.status in ("ready", "claimed") for row in manifests)):
                raise StoreError("partition_plan_incomplete")
            conn.execute(partition_plans.update().where(partition_plans.c.id == plan.id)
                .values(publication_status="failed", publication_error=error_code,
                        published_ms=self.clock()))
        return True

    def publish_partition_plan(self, lease: Lease, object_key: str, plan_version: str,
                               asset: AssetRecord,
                               looked_for: set[str] | None = None) -> dict[str, Any]:
        """Atomically promote a complete, consistent partition plan to one logical asset.

        This is the only method that copies provisional partition findings into the public
        findings table. Its transaction also reconciles the prior asset generation and marks the
        plan published, so a crash cannot expose half a partition set.
        """
        self.require_ledger()
        with self._read() as conn:
            publication_status = conn.execute(sa.select(partition_plans.c.publication_status)
                .where(partition_plans.c.run_id == lease.run_id)
                .where(partition_plans.c.object_key == object_key)
                .where(partition_plans.c.plan_version == plan_version)).scalar()
        if publication_status is None:
            raise StoreError("partition_plan_missing")
        if publication_status not in ("pending", "published"):
            raise StoreError("partition_plan_not_pending")
        profile, labels = self.partition_column_evidence(lease, object_key, plan_version)
        with self.engine.begin() as conn:
            self._fence(conn, lease)
            plan = conn.execute(sa.select(partition_plans.c.id,
                                          partition_plans.c.expected_parts,
                                          partition_plans.c.locator,
                                          partition_plans.c.publication_status,
                                          partition_plans.c.asset_id)
                .where(partition_plans.c.run_id == lease.run_id)
                .where(partition_plans.c.object_key == object_key)
                .where(partition_plans.c.plan_version == plan_version)
                .with_for_update()).first()
            if plan is None:
                raise StoreError("partition_plan_missing")
            if plan.locator != asset.locator:
                raise StoreError("partition_asset_identity_mismatch")
            if plan.publication_status == "published":
                return {"asset_id": plan.asset_id, "published": False, "new_finding_ids": []}
            if plan.publication_status != "pending":
                raise StoreError("partition_plan_not_pending")
            self._apply_partition_column_labels(conn, lease, object_key, plan_version, labels)
            manifested = {**asset.metadata,
                          "column_labels": labels,
                          "column_profile": profile,
                          "partition_plan_version": plan_version,
                          "partition_count": plan.expected_parts}
            prepared_asset = AssetRecord(asset.locator, asset.asset_digest, asset.scan_config_hash,
                                         asset.coverage, asset.tier, manifested)
            prior = conn.execute(sa.select(assets.c.id, assets.c.last_scanned_run_id)
                .where(assets.c.source_id == lease.source_id)
                .where(assets.c.locator == asset.locator)).first()
            self._restart_read(conn, lease, asset.locator, looked_for)
            asset_id = self._upsert_asset(conn, lease, prepared_asset, scanned=True)
            if prior is not None and prior.last_scanned_run_id is not None and looked_for is not None:
                conn.execute(findings.update()
                    .where(findings.c.asset_id == prior.id)
                    .where(findings.c.last_seen_run_id == prior.last_scanned_run_id)
                    .where(findings.c.entity.notin_(sorted(looked_for)))
                    .values(last_seen_run_id=lease.run_id))
            query = (sa.select(partition_findings.c.id,
                               partition_findings.c.structural_path,
                               partition_findings.c.entity,
                               partition_findings.c.normalization_version,
                               partition_findings.c.value_digest, partition_findings.c.key_id,
                               partition_findings.c.record_identity_key_id,
                               partition_findings.c.record_identity_digest,
                               partition_findings.c.detectors,
                               partition_findings.c.internal_label,
                               partition_findings.c.validation, partition_findings.c.score)
                .select_from(partition_findings.join(
                    partition_manifests,
                    partition_manifests.c.id == partition_findings.c.manifest_id))
                .where(partition_manifests.c.run_id == lease.run_id)
                .where(partition_manifests.c.object_key == object_key)
                .where(partition_manifests.c.plan_version == plan_version))
            batch: list[StoredFinding] = []
            new_findings = 0

            def flush() -> None:
                nonlocal new_findings
                if not batch:
                    return
                inserted: set[tuple[Any, ...]] = set()
                self._upsert_findings(conn, asset_id, batch, lease.run_id, inserted)
                new_findings += len(inserted)
                batch.clear()

            last_id = ""
            while True:
                rows = conn.execute(query.where(partition_findings.c.id > last_id)
                    .order_by(partition_findings.c.id).limit(FINDINGS_BATCH)).all()
                if not rows:
                    break
                last_id = rows[-1].id
                for row in rows:
                    detectors = row.detectors or ["unknown"]
                    for detector in detectors:
                        batch.append(StoredFinding(
                            segment_id="partition", start=0, end=1, entity=row.entity,
                            detector=detector, id=str(uuid.uuid4()),
                            anchor=Anchor(path=row.structural_path),
                            internal_label=row.internal_label, mappings=[],
                            structural_path=row.structural_path,
                            fingerprint=Fingerprint(key_id=row.key_id,
                                                    normalization_version=row.normalization_version,
                                                    digest=row.value_digest),
                            record_identity=(RecordIdentity(
                                key_id=row.record_identity_key_id,
                                digest=row.record_identity_digest)
                                if row.record_identity_digest else None),
                            validation=row.validation, score=row.score))
                    if len(batch) >= FINDINGS_BATCH:
                        flush()
            flush()
            task = conn.execute(sa.select(tasks.c.id, tasks.c.outcome)
                .where(tasks.c.run_id == lease.run_id)
                .where(tasks.c.object_key == object_key)
                .where(tasks.c.kind == "read").with_for_update()).first()
            if task is not None:
                outcome = dict(task.outcome or {})
                outcome.update(result="scanned", new=new_findings)
                conn.execute(tasks.update().where(tasks.c.id == task.id)
                             .values(outcome=outcome))
            conn.execute(partition_plans.update().where(partition_plans.c.id == plan.id)
                .values(publication_status="published", asset_id=asset_id,
                        published_ms=self.clock()))
            return {"asset_id": asset_id, "published": True,
                    "new_findings": new_findings, "column_labels": labels}

    def partition_counts(self, run_id: str, object_key: str,
                         plan_version: str) -> dict[str, int]:
        """Counts for a plan; only an all-committed plan is eligible for later publication."""
        with self.engine.connect() as conn:
            rows = conn.execute(sa.select(partition_manifests.c.status, sa.func.count())
                .where(partition_manifests.c.run_id == run_id)
                .where(partition_manifests.c.object_key == object_key)
                .where(partition_manifests.c.plan_version == plan_version)
                .group_by(partition_manifests.c.status)).all()
            expected = conn.execute(sa.select(partition_plans.c.expected_parts)
                .where(partition_plans.c.run_id == run_id)
                .where(partition_plans.c.object_key == object_key)
                .where(partition_plans.c.plan_version == plan_version)).scalar()
        result = {row.status: int(row[1]) for row in rows}
        if expected is not None:
            result["expected"] = int(expected)
        return result

    def partition_tier(self, lease: Lease, object_key: str,
                       plan_version: str) -> str:
        """Reduce staged findings to the same risk tier used by a sequential asset read."""
        with self.engine.begin() as conn:
            self._fence(conn, lease)
            labels: set[str] = set(conn.execute(sa.select(partition_findings.c.internal_label)
                .select_from(partition_findings.join(
                    partition_manifests,
                    partition_manifests.c.id == partition_findings.c.manifest_id))
                .where(partition_manifests.c.run_id == lease.run_id)
                .where(partition_manifests.c.object_key == object_key)
                .where(partition_manifests.c.plan_version == plan_version)
                .distinct()).scalars())
        for tier in ("RESTRICTED", "CONFIDENTIAL", "NAME_BASED_CANDIDATE"):
            if tier in labels:
                return tier
        return "UNDETERMINED" if not labels else "CONFIDENTIAL"

    def sweep_partitions(self, stale_after_ms: int, max_attempts: int = 3) -> dict[str, int]:
        """Requeue abandoned partition leases or mark exhausted work failed."""
        self.require_ledger()
        now = self.clock()
        with self.engine.begin() as conn:
            stale = conn.execute(sa.select(partition_manifests.c.id,
                                            partition_manifests.c.attempts)
                .where(partition_manifests.c.status == "claimed")
                .where(partition_manifests.c.heartbeat_ms < now - stale_after_ms)
                .with_for_update(skip_locked=True)).all()
            counts = {"ready": 0, "failed": 0}
            for row in stale:
                target = "failed" if row.attempts >= max_attempts else "ready"
                conn.execute(partition_manifests.update()
                    .where(partition_manifests.c.id == row.id)
                    .values(status=target, claimed_by=None, heartbeat_ms=None,
                            finished_ms=now if target == "failed" else None))
                counts[target] += 1
            failed_part = sa.exists().where(
                partition_manifests.c.run_id == partition_plans.c.run_id
            ).where(partition_manifests.c.object_key == partition_plans.c.object_key
            ).where(partition_manifests.c.plan_version == partition_plans.c.plan_version
            ).where(partition_manifests.c.status == "failed")
            open_part = sa.exists().where(
                partition_manifests.c.run_id == partition_plans.c.run_id
            ).where(partition_manifests.c.object_key == partition_plans.c.object_key
            ).where(partition_manifests.c.plan_version == partition_plans.c.plan_version
            ).where(partition_manifests.c.status.in_(("ready", "claimed")))
            conn.execute(partition_plans.update()
                .where(partition_plans.c.publication_status == "pending")
                .where(failed_part).where(~open_part)
                .values(publication_status="failed",
                        publication_error="partition_attempts_exhausted", published_ms=now))
        return counts

    def claim_tasks(self, worker: str, limit: int = 1,
                    run_id: str | None = None) -> list[TaskClaim]:
        """Ready tasks of running runs, claimed for this worker: each a new generation, its
        attempts counted. Rows another worker is claiming are skipped, never waited for. A run
        with a Pause or Stop asked for gives out no more tasks (gap T118)."""
        self.require_ledger()
        now = self.clock()
        with self.engine.begin() as conn:
            query = (sa.select(tasks.c.id, tasks.c.run_id, tasks.c.kind, tasks.c.generation,
                               tasks.c.ref_sealed, tasks.c.locator, runs.c.source_id,
                               runs.c.lease_generation, tasks.c.deferrals)
                     .join(runs, runs.c.id == tasks.c.run_id)
                     .where(tasks.c.status == "ready").where(tasks.c.not_before_ms <= now)
                     .where(runs.c.status == "running").where(runs.c.control.is_(None))
                     .order_by(tasks.c.created_ms, tasks.c.id).limit(limit)
                     .with_for_update(of=tasks, skip_locked=True))
            if run_id is not None:
                query = query.where(tasks.c.run_id == run_id)
            claimed = []
            for row in conn.execute(query).all():
                conn.execute(tasks.update().where(tasks.c.id == row.id).values(
                    status="claimed", generation=row.generation + 1, claimed_by=worker,
                    heartbeat_ms=now, attempts=tasks.c.attempts + 1))
                claimed.append(TaskClaim(
                    row.id, row.run_id, row.kind, int(row.generation) + 1,
                    Lease(row.source_id, row.run_id, int(row.lease_generation)),
                    row.ref_sealed, row.locator, int(row.deferrals)))
        return claimed

    def _fence_task(self, conn: sa.Connection, claim: TaskClaim, shared: bool = False) -> None:
        """The claim is still this task's and its run still holds the source (both renewed);
        else LeaseLost, and the transaction writes nothing. shared: the lease is checked under a
        shared row lock, not renewed (an object's commit): every worker of a run commits against
        the one lease row, and an exclusive lock held for a whole commit made their commits wait
        on each other. The lease cannot move while the commit holds it; the claim's heartbeat
        renews it (gap T114)."""
        updated = conn.execute(
            tasks.update().where(tasks.c.id == claim.task_id)
            .where(tasks.c.generation == claim.generation).where(tasks.c.status == "claimed")
            .values(heartbeat_ms=self.clock())).rowcount
        if updated != 1:
            raise LeaseLost()
        if not shared:
            self._fence(conn, claim.lease)
            return
        lease = claim.lease
        held = conn.execute(
            sa.select(leases.c.source_id).where(leases.c.source_id == lease.source_id)
            .where(leases.c.generation == lease.generation)
            .where(leases.c.holder_run_id == lease.run_id)
            .with_for_update(read=True)).scalar()
        if held is None:
            raise LeaseLost()

    def heartbeat_task(self, claim: TaskClaim) -> None:
        self.require_ledger()
        with self.engine.begin() as conn:
            self._fence_task(conn, claim)

    def commit_task(self, claim: TaskClaim, asset: AssetRecord,
                    stored: list[StoredFinding] | None,
                    events: list[tuple[str, dict[str, Any]]] | None = None,
                    looked_for: set[str] | None = None,
                    outcome: dict[str, Any] | None = None, *, done: bool = True,
                    carried: bool = False) -> dict[str, Any]:
        """One read task's outcome and the task done, in one transaction fenced on the claim and
        the run's lease (record_asset's writes): a replaced or duplicate worker writes nothing.
        outcome (what became of the object) is kept with the task, with how many findings were
        new (added to any "new" it already counts), for the run's summary. done=False: one part
        of a table read in parts (gap T115), written under the claim; the task stays claimed."""
        self.require_ledger()
        with self.engine.begin() as conn:
            self._fence_task(conn, claim, shared=True)
            result = self._record_asset(conn, claim.lease, asset, stored, events, looked_for,
                                        carried)
            if done:
                kept = None
                if outcome is not None:  # gap T122: with the new findings' labels, for alerts
                    by_label = dict(outcome.get("new_by", {}))
                    for label, n in new_by_label(stored, result["new_keys"]).items():
                        by_label[label] = by_label.get(label, 0) + n
                    kept = {**outcome, "new": outcome.get("new", 0) + len(result["new_keys"]),
                            "new_by": by_label, "asset_id": result["asset_id"]}
                conn.execute(tasks.update().where(tasks.c.id == claim.task_id).values(
                    status="done", finished_ms=self.clock(), claimed_by=None, outcome=kept,
                    ref_sealed=None))  # gap T114: an ended task keeps no raw reference
        return result

    def finish_task(self, claim: TaskClaim, outcome: dict[str, Any] | None = None) -> None:
        """A task with nothing of its own to write (a discovery) done, fenced as a commit;
        outcome: what it did, for the run's end (gap T126: the change checkpoint)."""
        self.require_ledger()
        with self.engine.begin() as conn:
            self._fence_task(conn, claim)
            conn.execute(tasks.update().where(tasks.c.id == claim.task_id).values(
                status="done", finished_ms=self.clock(), claimed_by=None, outcome=outcome,
                ref_sealed=None))

    def fail_task(self, claim: TaskClaim, code: str, retry_after_ms: int | None = None,
                  max_attempts: int = 3) -> None:
        """A task that could not be done: ready again after retry_after_ms (a throttled source),
        or failed with its code (counted against the run, never as nothing found). A retry is an
        attempt: once max_attempts claims have tried it, it fails, so a source that stays away
        cannot hold a run open for good (gap T114)."""
        self.require_ledger()
        now = self.clock()
        with self.engine.begin() as conn:
            self._fence_task(conn, claim)
            if retry_after_ms is not None and conn.execute(
                    sa.select(tasks.c.attempts).where(tasks.c.id == claim.task_id)
            ).scalar_one() >= max_attempts:
                retry_after_ms = None
            values: dict[str, Any] = (
                {"status": "ready", "not_before_ms": now + retry_after_ms, "claimed_by": None,
                 "heartbeat_ms": None, "error_code": code}
                if retry_after_ms is not None else
                {"status": "failed", "finished_ms": now, "claimed_by": None, "error_code": code,
                 "ref_sealed": None})
            conn.execute(tasks.update().where(tasks.c.id == claim.task_id).values(**values))
            if retry_after_ms is None:
                self._hold_failed_object(conn, claim.task_id, code)

    def _hold_failed_object(self, conn: sa.Connection, task_id: str, code: str) -> None:
        """A read task that failed for good records its object under the run as failed:<code>,
        as run_job records a failed read: listed by this run, its earlier findings kept (and
        unverified), never taken to be gone (gap T114)."""
        task = conn.execute(sa.select(tasks.c.run_id, tasks.c.kind, tasks.c.locator)
                            .where(tasks.c.id == task_id)).one()
        if task.kind != "read" or task.locator is None:
            return
        source_id: str = conn.execute(sa.select(runs.c.source_id)
                                 .where(runs.c.id == task.run_id)).scalar_one()
        values = {"coverage": f"failed:{code}", "last_seen_run_id": task.run_id,
                  "removed_run_id": None}
        if conn.execute(assets.update().where(assets.c.source_id == source_id)
                        .where(assets.c.locator == task.locator).values(**values)).rowcount == 0:
            conn.execute(assets.insert().values(
                id=str(uuid.uuid4()), source_id=source_id, locator=task.locator,
                tier="UNDETERMINED", asset_metadata={}, **values))

    def defer_task(self, claim: TaskClaim, code: str, until_ms: int) -> None:
        """gap T117: a task whose provider asked to be left alone: ready again at until_ms, holding
        no worker meanwhile. A deferral is not an attempt: it is counted apart."""
        self.require_ledger()
        with self.engine.begin() as conn:
            self._fence_task(conn, claim)
            conn.execute(tasks.update().where(tasks.c.id == claim.task_id).values(
                status="ready", not_before_ms=until_ms, claimed_by=None, heartbeat_ms=None,
                error_code=code, attempts=tasks.c.attempts - 1,
                deferrals=tasks.c.deferrals + 1))

    # --- provider budgets (gap T117) -----------------------------------------------------------
    def _budget_row(self, conn: sa.Connection, scope: str) -> None:
        insert: Any
        if self.engine.dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert
        conn.execute(insert(provider_budgets).values(
            scope=scope, blocked_until_ms=0, window_ms=0, window_count=0).on_conflict_do_nothing())

    def scope_blocked_until(self, scope: str) -> int:
        """Until when (epoch ms) a provider scope asked to be left alone; 0 if it did not."""
        with self._read() as conn:
            value = conn.execute(sa.select(provider_budgets.c.blocked_until_ms)
                                 .where(provider_budgets.c.scope == scope)).scalar()
        return int(value or 0)

    def block_scope(self, scope: str, until_ms: int) -> None:
        """A provider scope's Retry-After, for every worker; a later time already set stays."""
        with self.engine.begin() as conn:
            self._budget_row(conn, scope)
            conn.execute(provider_budgets.update().where(provider_budgets.c.scope == scope)
                         .where(provider_budgets.c.blocked_until_ms < until_ms)
                         .values(blocked_until_ms=until_ms))

    def take_request(self, scope: str, per_minute: int) -> int:
        """One request of a scope's per-minute allowance, shared by every worker: 0 when taken,
        else the ms until the next minute's allowance. Each step is one conditional UPDATE, so
        two workers never both take the last request."""
        now = self.clock()
        window = now - now % 60_000
        with self.engine.begin() as conn:
            self._budget_row(conn, scope)
            here = provider_budgets.c.scope == scope
            if conn.execute(provider_budgets.update().where(here)
                            .where(provider_budgets.c.window_ms < window)
                            .values(window_ms=window, window_count=1)).rowcount:
                return 0
            if conn.execute(provider_budgets.update().where(here)
                            .where(provider_budgets.c.window_ms == window)
                            .where(provider_budgets.c.window_count < per_minute)
                            .values(window_count=provider_budgets.c.window_count + 1)).rowcount:
                return 0
        return window + 60_000 - now

    def shared_limit(self, scope: str, per_minute: int | None, ttl_ms: int) -> int | None:
        """sap R8: the strictest per-minute limit a job declared for a provider scope shared by
        several jobs, live while its job keeps asking (within ttl_ms); None when none is.
        per_minute: this job's own, declared here; it replaces the kept one when that one has
        lapsed or is no stricter, so a looser job never raises it and a job that loosens its own
        stops holding the others once ttl_ms passes. The limit's row is its own provider_budgets
        row (scope is its digest): window_ms when it was last declared, window_count the limit."""
        now = self.clock()
        here = provider_budgets.c.scope == scope
        if per_minute is not None:
            with self.engine.begin() as conn:
                self._budget_row(conn, scope)
                conn.execute(provider_budgets.update().where(here).where(sa.or_(
                    provider_budgets.c.window_ms <= now - ttl_ms,
                    provider_budgets.c.window_count >= per_minute))
                    .values(window_ms=now, window_count=per_minute))
        with self._read() as conn:
            row = conn.execute(sa.select(provider_budgets.c.window_ms,
                                         provider_budgets.c.window_count).where(here)).first()
        if row is None or row.window_ms <= now - ttl_ms or row.window_count < 1:
            return None
        return int(row.window_count)

    def acquire_provider_slot(self, scope: str, limit: int, ttl_ms: int) -> str | None:
        """Atomically acquire one live permit, serialized across SQLite and PostgreSQL workers."""
        now = self.clock()
        token = str(uuid.uuid4())
        with self.engine.begin() as conn:
            self._budget_row(conn, scope)
            # SQLite writers already hold BEGIN IMMEDIATE; PostgreSQL serializes by locking its
            # per-scope budget row so concurrent first acquisitions cannot both pass the count.
            conn.execute(sa.select(provider_budgets.c.scope)
                         .where(provider_budgets.c.scope == scope).with_for_update()).first()
            conn.execute(provider_slots.delete().where(provider_slots.c.scope == scope)
                         .where(provider_slots.c.expires_ms <= now))
            active = conn.execute(sa.select(sa.func.count()).select_from(provider_slots)
                                  .where(provider_slots.c.scope == scope)).scalar_one()
            if int(active) >= limit:
                return None
            conn.execute(provider_slots.insert().values(
                token=token, scope=scope, expires_ms=now + ttl_ms))
        return token

    def renew_provider_slot(self, scope: str, token: str, ttl_ms: int) -> bool:
        """Extend a live permit. An expired permit cannot be resurrected after another claim."""
        now = self.clock()
        with self.engine.begin() as conn:
            changed = conn.execute(provider_slots.update()
                                   .where(provider_slots.c.scope == scope)
                                   .where(provider_slots.c.token == token)
                                   .where(provider_slots.c.expires_ms > now)
                                   .values(expires_ms=now + ttl_ms)).rowcount
        return changed == 1

    def release_provider_slot(self, scope: str, token: str) -> None:
        """Release a permit when its source connection is returned."""
        with self.engine.begin() as conn:
            conn.execute(provider_slots.delete().where(provider_slots.c.scope == scope)
                         .where(provider_slots.c.token == token))

    def keep_waiting_runs(self, older_than_ms: int) -> int:
        """gap T127: the lease of a running ledger run with a task ready (waiting on its provider,
        or due and queued behind workers busy with other runs) renewed, so a run whose tasks all
        wait holds its source as a run being read does. Only a live worker's loop calls it: a run
        whose workers all stopped goes stale as before. A lease beaten within older_than_ms is
        left alone. Returns how many."""
        self.require_ledger()
        now = self.clock()
        waiting = (sa.exists().where(tasks.c.run_id == runs.c.id)
                   .where(tasks.c.status == "ready"))
        kept = 0
        with self.engine.begin() as conn:
            rows = conn.execute(
                sa.select(runs.c.id, runs.c.source_id, runs.c.lease_generation)
                .join(leases, leases.c.holder_run_id == runs.c.id)
                .where(runs.c.status == "running").where(waiting)
                .where(leases.c.heartbeat_ms < now - older_than_ms)).all()
            for row in rows:
                kept += conn.execute(
                    leases.update().where(leases.c.source_id == row.source_id)
                    .where(leases.c.holder_run_id == row.id)
                    .where(leases.c.generation == row.lease_generation)
                    .values(heartbeat_ms=now)).rowcount
        return kept

    def sweep_tasks(self, stale_after_ms: int, max_attempts: int = 3) -> dict[str, int]:
        """Claims whose worker stopped beating: ready again for another, or dead (counted as
        failed, code task_attempts_exhausted) after max_attempts. Returns the counts."""
        self.require_ledger()
        now = self.clock()
        out = {"ready": 0, "dead": 0}
        with self.engine.begin() as conn:
            rows = conn.execute(
                sa.select(tasks.c.id, tasks.c.attempts).where(tasks.c.status == "claimed")
                .where(tasks.c.heartbeat_ms < now - stale_after_ms)
                .with_for_update(skip_locked=True)).all()
            for row in rows:
                dead = row.attempts >= max_attempts
                conn.execute(tasks.update().where(tasks.c.id == row.id).values(
                    status="dead" if dead else "ready", claimed_by=None, heartbeat_ms=None,
                    finished_ms=now if dead else None,
                    error_code="task_attempts_exhausted" if dead else "task_worker_lost",
                    **({"ref_sealed": None} if dead else {})))
                if dead:
                    self._hold_failed_object(conn, row.id, "task_attempts_exhausted")
                out["dead" if dead else "ready"] += 1
        return out

    def fail_ledger_run(self, claim: TaskClaim, code: str) -> None:
        """A discovery that failed (the source could not be listed): the task failed and the run
        with it, as run_job fails a run whose listing fails. Objects already read keep their
        results, the others their earlier state; nothing is taken to be gone."""
        self.require_ledger()
        now = self.clock()
        with self.engine.begin() as conn:
            self._fence_task(conn, claim)
            conn.execute(tasks.update().where(tasks.c.id == claim.task_id).values(
                status="failed", finished_ms=now, claimed_by=None, error_code=code))
            # what the listing added before it failed is never read: cancelled, unsealed
            self._cancel_open_tasks(conn, claim.run_id, now, "run_failed")
            self._close_ledger_run(conn, claim.lease, "failed", {"error": code}, code,
                                   [("run_failed", {"run_id": claim.run_id, "error": code})])

    def _close_ledger_run(self, conn: sa.Connection, lease: Lease, status: str,
                          summary: dict[str, Any], error_code: str | None,
                          events: list[tuple[str, dict[str, Any]]] | None = None) -> None:
        conn.execute(runs.update().where(runs.c.id == lease.run_id).values(
            status=status, finished_ms=self.clock(), summary=summary, error_code=error_code))
        self._keep_summaries(conn, [lease.source_id])  # gap T131: the run's end
        for kind, payload in events or []:  # gap T122: in the run's last transaction, as finish_run
            self._enqueue(conn, lease.run_id, kind, payload)
        conn.execute(run_credentials.delete().where(run_credentials.c.run_id == lease.run_id))
        conn.execute(leases.update().where(leases.c.source_id == lease.source_id)
                     .where(leases.c.generation == lease.generation)
                     .values(holder_run_id=None, heartbeat_ms=None))

    # --- gap T117 S9c: change feeds -----------------------------------------------
    def change_checkpoint(self, source_id: str) -> dict[str, Any] | None:
        """The source's change checkpoint (a connector's state for reading changes), or None."""
        with self._read() as conn:
            state = conn.execute(sa.select(change_checkpoints.c.state)
                                 .where(change_checkpoints.c.source_id == source_id)).scalar()
        return dict(state) if state is not None else None

    def save_change_checkpoint(self, lease: Lease, state: dict[str, Any]) -> None:
        """The run's new checkpoint, fenced on its lease: a replaced run moves nothing."""
        with self.engine.begin() as conn:
            self._fence(conn, lease)
            self._keep_checkpoint(conn, lease, state)

    def _keep_checkpoint(self, conn: Any, lease: Lease, state: dict[str, Any]) -> None:
        values = {"state": state, "run_id": lease.run_id, "updated_ms": self.clock()}
        moved = conn.execute(change_checkpoints.update()
                             .where(change_checkpoints.c.source_id == lease.source_id)
                             .values(**values)).rowcount
        if not moved:
            conn.execute(change_checkpoints.insert().values(source_id=lease.source_id, **values))

    def drop_change_checkpoint(self, lease: Lease) -> None:
        """No more changes from this checkpoint (it expired): changes runs wait for a full run."""
        with self.engine.begin() as conn:
            self._fence(conn, lease)
            conn.execute(change_checkpoints.delete()
                         .where(change_checkpoints.c.source_id == lease.source_id))

    def asset_metadata_of(self, source_id: str) -> list[tuple[str, str, dict[str, Any]]]:
        """(asset id, masked locator, metadata) of the source's assets still counted as listed,
        for matching a change feed's ids to assets."""
        with self._read() as conn:
            rows = conn.execute(sa.select(assets.c.id, assets.c.locator, assets.c.asset_metadata)
                                .where(assets.c.source_id == source_id)
                                .where(assets.c.removed_run_id.is_(None))).all()
        return [(str(r.id), str(r.locator), dict(r.asset_metadata or {})) for r in rows]

    def remove_assets(self, lease: Lease, asset_ids: list[str]) -> int:
        """Assets a change feed reported deleted or moved out of the scanned folder: no longer
        listed from this run on (the user's choice: gone at once). Their findings stay as the
        last read found them, reported asset_not_listed."""
        if not asset_ids:
            return 0
        with self.engine.begin() as conn:
            self._fence(conn, lease)
            return int(conn.execute(
                assets.update().where(assets.c.source_id == lease.source_id)
                .where(assets.c.id.in_(asset_ids)).where(assets.c.removed_run_id.is_(None))
                .values(removed_run_id=lease.run_id)).rowcount)

    def run_credential(self, identity: str) -> Any:
        """gap T117 S9b: a ledger run's shared credential row as it is now (no lock), or None."""
        self.require_ledger()
        with self._read() as conn:
            return conn.execute(sa.select(run_credentials)
                                .where(run_credentials.c.identity == identity)).one_or_none()

    @contextlib.contextmanager
    def locked_run_credential(self, identity: str, run_id: str) -> Iterator["CredentialHold"]:
        """gap T117 S9b: the run's shared credential row, locked (FOR UPDATE) until the block
        ends, so one worker at a time refreshes it; what the block puts in hold.new is written
        as the next version when it ends. An error inside writes nothing."""
        self.require_ledger()
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        with self.engine.begin() as conn:
            # the run's row held (FOR SHARE) while its credential is: a run that ended keeps no
            # credential, and one ending waits for this block, then removes it (gap T117 S9b)
            status = conn.execute(sa.select(runs.c.status).where(runs.c.id == run_id)
                                  .with_for_update(read=True)).scalar()
            if status not in ("running", "paused"):
                raise LeaseLost()
            conn.execute(pg_insert(run_credentials).values(
                identity=identity, run_id=run_id, version=0, access_sealed=None,
                access_expires_ms=0, refresh_sealed=None, updated_ms=self.clock())
                .on_conflict_do_nothing())
            row = conn.execute(sa.select(run_credentials)
                               .where(run_credentials.c.identity == identity)
                               .with_for_update()).one()
            hold = CredentialHold(row)
            yield hold
            if hold.new is not None:
                access, expires_ms, refresh = hold.new
                conn.execute(run_credentials.update()
                             .where(run_credentials.c.identity == identity).values(
                                 version=row.version + 1, access_sealed=access,
                                 access_expires_ms=expires_ms, refresh_sealed=refresh,
                                 updated_ms=self.clock()))

    def finish_ledger_runs(self, compose: Callable[..., list[tuple[str, dict[str, Any]]]]
                           | None = None) -> list[str]:
        """Finish a run only after both asset tasks and partition plans are settled. A pending
        publication keeps the run open; failed partition plans make it partial. Discovery
        failures still fail the run, and the summary counts objects as run_job's does.

        gap T118 (infra R7): a run with a Pause or Stop asked for settles once no task or
        partition is claimed. Pause retains queued tasks and plans for Resume. Stop cancels queued
        tasks and partitions and ends without treating unread work as gone.

        gap T122: compose(job_snapshot, versions, run_id, status, summary, tasks) gives a
        completed or partial run's alert events, enqueued in the transaction that ends it; a run
        whose discovery failed enqueues run_failed, as run_job does."""
        self.require_ledger()
        open_task = (sa.exists().where(tasks.c.run_id == runs.c.id)
                     .where(tasks.c.status.in_(("ready", "claimed"))))
        claimed_task = (sa.exists().where(tasks.c.run_id == runs.c.id)
                        .where(tasks.c.status == "claimed"))
        open_partition_plan = (sa.exists().where(partition_plans.c.run_id == runs.c.id)
                               .where(partition_plans.c.publication_status == "pending"))
        claimed_partition = (sa.exists().where(partition_manifests.c.run_id == runs.c.id)
                             .where(partition_manifests.c.status == "claimed"))
        finished = []
        with self.engine.begin() as conn:
            rows = conn.execute(
                sa.select(runs.c.id, runs.c.source_id, runs.c.lease_generation, runs.c.versions,
                          runs.c.control, runs.c.job_snapshot)
                .where(runs.c.status == "running")
                .where(sa.exists().where(tasks.c.run_id == runs.c.id))
                .where(sa.or_(sa.and_(~open_task, ~open_partition_plan),
                              sa.and_(runs.c.control.isnot(None), ~claimed_task,
                                      ~claimed_partition)))
                .with_for_update(of=runs, skip_locked=True)).all()
            for row in rows:
                lease = Lease(row.source_id, row.id, int(row.lease_generation))
                try:
                    self._fence(conn, lease)
                except LeaseLost:
                    continue  # another run took the source; that run's start marked this one
                if row.control == "pause":
                    conn.execute(runs.update().where(runs.c.id == row.id)
                                 .values(status="paused"))
                    self._keep_summaries(conn, [row.source_id])  # gap T131: what it read
                    finished.append(row.id)
                    continue
                if row.control == "stop":
                    conn.execute(tasks.update().where(tasks.c.run_id == row.id)
                                 .where(tasks.c.status == "ready")
                                 .values(status="cancelled", finished_ms=self.clock(),
                                         error_code="run_stopped"))
                    conn.execute(partition_manifests.update()
                                 .where(partition_manifests.c.run_id == row.id)
                                 .where(partition_manifests.c.status == "ready")
                                 .values(status="cancelled", finished_ms=self.clock()))
                    conn.execute(partition_plans.update()
                                 .where(partition_plans.c.run_id == row.id)
                                 .where(partition_plans.c.publication_status == "pending")
                                 .values(publication_status="cancelled",
                                         publication_error="run_stopped",
                                         published_ms=self.clock()))
                found = _TaskRows(conn, row.id)
                discovery = conn.execute(
                    sa.select(tasks.c.status, tasks.c.error_code, tasks.c.outcome)
                    .where(tasks.c.run_id == row.id).where(tasks.c.kind == "discover")
                    .order_by(tasks.c.created_ms, tasks.c.id)).all()
                if row.control != "stop" and any(t.status != "done" for t in discovery):
                    code = next(t.error_code for t in discovery if t.status != "done")
                    self._close_ledger_run(conn, lease, "failed", {"error": code}, code,
                                           [("run_failed", {"run_id": row.id, "error": code})])
                    finished.append(row.id)
                    continue
                summary = _ledger_summary(found, row.versions)
                partition_failures = conn.execute(sa.select(
                    partition_plans.c.publication_error, sa.func.count())
                    .where(partition_plans.c.run_id == row.id)
                    .where(partition_plans.c.publication_status == "failed")
                    .group_by(partition_plans.c.publication_error)).all()
                if partition_failures:
                    failures = summary.setdefault("failures", {})
                    for failure in partition_failures:
                        name = failure[0] or "partition_failed"
                        failures[name] = failures.get(name, 0) + int(failure[1])
                    summary["partitions_failed"] = sum(int(failure[1])
                                                        for failure in partition_failures)
                status = "stopped" if row.control == "stop" else \
                    "partial" if summary["failures"] else "completed"
                events = compose(row.job_snapshot, row.versions, row.id, status, summary, found) \
                    if compose is not None and status != "stopped" else []
                checkpoint = next((t.outcome["checkpoint"] for t in discovery
                                   if t.outcome and "checkpoint" in t.outcome), None)
                if checkpoint is not None and status != "stopped":  # gap T126, as run_job
                    self._keep_checkpoint(conn, lease, checkpoint)
                self._close_ledger_run(conn, lease, status, summary, None, events)
                finished.append(row.id)
        return finished

    def ledger_progress(self, run_id: str) -> bool:
        """A ledger run's progress for the Scans page: objects listed (once its discovery is
        done) and objects ended. A done read task whose partition plan is pending is not counted
        as ended until its logical asset has been published or the plan has failed. Only while it
        runs: False when it no longer does."""
        self.require_ledger()
        with self.engine.begin() as conn:
            found = {(str(r.kind), str(r.status)): int(r.n) for r in conn.execute(
                sa.select(tasks.c.kind, tasks.c.status, sa.func.count().label("n"))
                .where(tasks.c.run_id == run_id).group_by(tasks.c.kind, tasks.c.status)).all()}
            listed = sum(n for (kind, _), n in found.items() if kind == "read")
            ended = sum(n for (kind, status), n in found.items()
                        if kind == "read" and status in ("done", "failed", "dead"))
            pending_plan_read = partition_plans.join(
                tasks, sa.and_(tasks.c.run_id == partition_plans.c.run_id,
                               tasks.c.object_key == partition_plans.c.object_key))
            awaiting_publication = conn.execute(
                sa.select(sa.func.count(sa.distinct(partition_plans.c.object_key)))
                .select_from(pending_plan_read)
                .where(partition_plans.c.run_id == run_id)
                .where(partition_plans.c.publication_status == "pending")
                .where(tasks.c.kind == "read").where(tasks.c.status == "done")
            ).scalar_one()
            ended = max(0, ended - int(awaiting_publication))
            discovered = found.get(("discover", "done"), 0) > 0
            return bool(conn.execute(
                runs.update().where(runs.c.id == run_id).where(runs.c.status == "running")
                .values(assets_total=listed if discovered else None, assets_done=ended)).rowcount)

    def run_job_state(self, run_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """The job and versions a run started with (a ledger worker reads it as they say)."""
        with self._read() as conn:
            row = conn.execute(sa.select(runs.c.job_snapshot, runs.c.versions)
                               .where(runs.c.id == run_id)).one()
        return dict(row.job_snapshot), dict(row.versions)

    def task_counts(self, run_id: str) -> dict[str, int]:
        """A run's tasks by status (every status, zero included)."""
        self.require_ledger()
        with self._read() as conn:
            found: dict[str, int] = {str(row[0]): int(row[1]) for row in conn.execute(
                sa.select(tasks.c.status, sa.func.count()).where(tasks.c.run_id == run_id)
                .group_by(tasks.c.status)).all()}
        return {status: int(found.get(status, 0)) for status in TASK_STATUSES}

    def run_progress(self, lease: Lease, total: int | None, done: int, found: int) -> None:
        """How far a run has got: files listed (None while the listing goes on, gap T113), files
        read, findings those held. Fenced, so a superseded run writes nothing."""
        with self.engine.begin() as conn:
            self._fence(conn, lease)
            conn.execute(runs.update().where(runs.c.id == lease.run_id).values(
                assets_total=total, assets_done=done, findings_found=found))

    def run_control(self, run_id: str) -> tuple[str, str | None] | None:
        """(action, who) of a Pause or Stop asked for on a running run, or None."""
        with self._read() as conn:
            row = conn.execute(sa.select(runs.c.control, runs.c.control_by)
                               .where(runs.c.id == run_id)).one_or_none()
        return None if row is None or row.control is None else (row.control, row.control_by)

    def control_run(self, run_id: str, action: str, actor: str,
                    only_owner: bool = False, stale_after_ms: int = STALE_RUN_MS) -> str:
        """web W41: a reviewer's Pause, Resume or Stop on a source run. Returns the run's
        state after it, or raises ValueError with a code.

        Pause and Stop on a running run are requests the runner reads between files; the run
        then ends paused or stopped, and the files it read keep their results. Stop on a
        paused run ends it at once. Resume on a paused run asks for the source again (Run Now
        for a folder source: the new run skips the files already read and unchanged); only a
        source the worker runs can be resumed from here.

        web W11 (PRD S8; web K18): with only_owner, only the person who started the run may
        control it (owner_required); a scheduled run has no owner."""
        now = self.clock()
        with self.engine.begin() as conn:
            row = conn.execute(sa.select(runs.c.status, runs.c.control, runs.c.started_by,
                                         runs.c.source_id, sources.c.name, runs.c.summary,
                                         runs.c.versions, runs.c.lease_generation)
                               .join(sources, runs.c.source_id == sources.c.id)
                               .where(runs.c.id == run_id)
                               .where(~sa.exists().where(source_revocations.c.name == sources.c.name))
                               # locked first (runs, then leases), in finish_ledger_runs' order
                               .with_for_update(of=runs)).one_or_none()
            if row is None:
                raise ValueError("run_not_found")
            if only_owner and row.started_by != actor:
                raise ValueError("owner_required")
            if row.status == "running" and action == "stop":
                # web W92: no worker is left to read a request between files, so Stop ends the
                # run now and frees its lease (a new generation fences out a writer that wakes)
                lease = conn.execute(sa.select(leases)
                                     .where(leases.c.source_id == row.source_id)).one_or_none()
                if _worker_gone(lease, run_id, now, stale_after_ms):
                    if lease is not None and lease.holder_run_id == run_id:
                        conn.execute(leases.update()
                                     .where(leases.c.source_id == row.source_id)
                                     .where(leases.c.generation == lease.generation)
                                     .values(generation=lease.generation + 1, holder_run_id=None,
                                             heartbeat_ms=None))
                    conn.execute(runs.update().where(runs.c.id == run_id)
                                 .where(runs.c.status == "running")
                                 .values(status="stopped", control="stop", control_by=actor,
                                         control_ms=now, finished_ms=now))
                    self._cancel_ledger_tasks(conn, run_id, row.source_id, now)
                    self._keep_summaries(conn, [row.source_id])  # gap T131: the run's end
                    return "stopped"
            if row.status == "running" and action in ("pause", "stop"):
                if row.control == "pause" and action == "stop":  # web W92: Stop overrides a pause
                    conn.execute(runs.update().where(runs.c.id == run_id)
                                 .where(runs.c.status == "running")
                                 .where(runs.c.control == "pause")
                                 .values(control="stop", control_by=actor, control_ms=now))
                    return "stop_requested"
                if row.control is not None:
                    return f"{row.control}_requested"
                conn.execute(runs.update().where(runs.c.id == run_id)
                             .where(runs.c.status == "running").where(runs.c.control.is_(None))
                             .values(control=action, control_by=actor, control_ms=now))
                return f"{action}_requested"
            if row.status == "paused" and action == "stop":
                conn.execute(runs.update().where(runs.c.id == run_id).where(runs.c.status == "paused")
                             .values(status="stopped", control="stop", control_by=actor, control_ms=now))
                self._cancel_ledger_tasks(conn, run_id, row.source_id, now)
                self._keep_summaries(conn, [row.source_id])  # gap T131: the run's end
                return "stopped"
            if row.status == "paused" and action == "resume" and "ledger" in (row.versions or {}):
                # gap T118: a paused ledger run goes on as the same run, its tasks still queued,
                # if it still holds its source (a later run may have taken the lease meanwhile)
                held = conn.execute(leases.update()
                                    .where(leases.c.source_id == row.source_id)
                                    .where(leases.c.generation == row.lease_generation)
                                    .where(leases.c.holder_run_id == run_id)
                                    .values(heartbeat_ms=now)).rowcount
                if held != 1:
                    raise ValueError("run_not_resumable")
                conn.execute(runs.update().where(runs.c.id == run_id).where(runs.c.status == "paused")
                             .values(status="running", control=None, control_by=actor,
                                     control_ms=now))
                return "resumed"
            if row.status == "paused" and action == "resume":
                kind = conn.execute(sa.select(folder_sources.c.kind)
                                    .where(folder_sources.c.name == row.name)).scalar()
                if kind is None:
                    raise ValueError("run_not_resumable")
                # web W113: a resumed run keeps the paused run's choices for that scan
                options = (row.summary or {}).get("scan_options") if isinstance(row.summary, dict) else None
                conn.execute(folder_sources.update().where(folder_sources.c.name == row.name)
                             .values(requested_by=actor, requested_ms=now, request_options=options))
                self._source_event(conn, row.name, kind, "scan_resumed", None, actor)
                conn.execute(runs.update().where(runs.c.id == run_id).where(runs.c.status == "paused")
                             .values(status="resumed", control="resume", control_by=actor,
                                     control_ms=now))
                return "resumed"
            raise ValueError("run_not_controllable")

    @staticmethod
    def _cancel_open_tasks(conn: sa.Connection, run_id: str, now: int, code: str) -> int:
        """A ledger run's tasks not yet done cancelled with code, their sealed references
        dropped (gap T114). Returns how many."""
        return int(conn.execute(tasks.update().where(tasks.c.run_id == run_id)
                                .where(tasks.c.status.in_(("ready", "claimed")))
                                .values(status="cancelled", finished_ms=now, claimed_by=None,
                                        error_code=code, ref_sealed=None)).rowcount)

    @classmethod
    def _cancel_ledger_tasks(cls, conn: sa.Connection, run_id: str, source_id: str, now: int,
                             code: str = "run_stopped") -> None:
        """gap T118: a stopped (or abandoned) ledger run's tasks not yet done cancelled, its
        shared credential removed and its lease let go if it still holds it; the credential
        goes even when no task was left (gap T117 S9b)."""
        cls._cancel_open_tasks(conn, run_id, now, code)
        # Provider partitions hold sealed references and continuation cursors separately from
        # ordinary ledger tasks. Retire and blank those refs so no queued partition can resume.
        conn.execute(partition_manifests.update().where(
            partition_manifests.c.run_id == run_id)
            .where(partition_manifests.c.status.in_(("ready", "claimed")))
            .values(status="cancelled", finished_ms=now, claimed_by=None,
                    ref_sealed=b"", checkpoint_sealed=None))
        conn.execute(run_credentials.delete().where(run_credentials.c.run_id == run_id))
        conn.execute(leases.update().where(leases.c.source_id == source_id)
                     .where(leases.c.holder_run_id == run_id)
                     .values(holder_run_id=None, heartbeat_ms=None))

    def request_after_uploads(self, name: str, started_by: str | None,
                              options: dict[str, Any] | None = None) -> bool:
        """web W41: a saved source's run that gave way to an upload is asked for again, for
        whoever asked for it first; the worker records it. False for a source run from the
        command line (it goes on at its next scheduled run). web W113: with the run's choices."""
        with self.engine.begin() as conn:
            kind = conn.execute(sa.select(folder_sources.c.kind)
                                .where(folder_sources.c.name == name)).scalar()
            if kind is None:
                return False
            conn.execute(folder_sources.update().where(folder_sources.c.name == name)
                         .values(requested_by=started_by, requested_ms=self.clock(),
                                 request_options=options))
            self._source_event(conn, name, kind, "gave_way_to_uploads", None, "worker")
        return True

    def upload_work_waiting(self) -> bool:
        """web W41: an upload scan or a redaction is queued, so a folder run gives way to it
        between files (uploads first, gap T59)."""
        with self._read() as conn:
            scan = conn.execute(sa.select(scans.c.id).where(scans.c.state == "queued").limit(1)).first()
            redaction = conn.execute(sa.select(redaction_runs.c.id)
                                     .where(redaction_runs.c.state == "queued").limit(1)).first()
        return scan is not None or redaction is not None

    def source_runs(self, since_ms: int, limit: int = 200,
                    stale_after_ms: int = STALE_RUN_MS) -> tuple[list[dict[str, Any]], bool]:
        """web W41: full runs of every source for the Scans page, newest first: those started
        since `since_ms`, and every one running or paused whenever it started. No locator,
        no value. (rows, truncated)."""
        listed = ("running", "paused", "resumed", "stopped", "completed", "partial", "failed",
                  "abandoned", "superseded")
        now = self.clock()
        with self._read() as conn:
            found = conn.execute(
                sa.select(runs.c.id, runs.c.status, runs.c.started_ms, runs.c.finished_ms,
                          runs.c.assets_total, runs.c.assets_done, runs.c.findings_found,
                          runs.c.started_by, runs.c.control, runs.c.control_by, runs.c.error_code,
                          runs.c.summary, sources.c.name, sources.c.kind,
                          sources.c.id.label("source_id"),
                          folder_sources.c.name.label("folder"),
                          leases.c.holder_run_id, leases.c.heartbeat_ms)  # web W92
                .join(sources, runs.c.source_id == sources.c.id)
                .outerjoin(folder_sources, folder_sources.c.name == sources.c.name)
                .outerjoin(leases, leases.c.source_id == sources.c.id)
                .where(runs.c.status.in_(listed))
                # An upload scan's own runs are its rows already (it owns a source of kind upload).
                .where(sources.c.kind != "upload")
                .where(~sa.exists().where(source_revocations.c.name == sources.c.name))
                .where(sa.or_(runs.c.kind.is_(None), runs.c.kind != "changes"))
                .where(sa.or_(runs.c.started_ms >= since_ms,
                              runs.c.status.in_(("running", "paused", "resumed"))))
                .order_by(runs.c.started_ms.desc()).limit(limit + 1)).all()
        # A resumed run stands for the run that goes on until that one has started: then the
        # newer run is listed, and the resumed one is not (one row per scan, not two).
        newest: dict[str, int] = {}
        for r in found:
            newest[r.name] = max(newest.get(r.name, 0), r.started_ms)
        found = [r for r in found if r.status != "resumed" or r.started_ms == newest[r.name]]
        rows = [{
            "id": r.id, "source": r.name, "kind": r.kind, "status": r.status,
            "source_id": r.source_id,  # web W46: its findings are /findings?source=<this>
            "started_ms": r.started_ms, "finished_ms": r.finished_ms,
            "assets_total": r.assets_total, "assets_done": r.assets_done,
            "findings_found": r.findings_found, "started_by": r.started_by,
            "control": r.control, "control_by": r.control_by, "error_code": r.error_code,
            "reason": (r.summary or {}).get("reason"),
            # Only bounded count fields cross the scan-history API. Connector summaries may
            # contain provider-specific metadata; never return that map wholesale.
            "sap_telemetry": _sap_run_telemetry(r.kind, r.summary),
            "resumable": r.folder is not None,  # the worker runs it, so Resume can ask again
            # web W92: running with no worker behind it (killed, restarted): only Stop helps
            "stale": r.status == "running" and _worker_gone(r, r.id, now, stale_after_ms),
        } for r in found[:limit]]
        return rows, len(found) > limit

    # --- assets and findings -----------------------------------------------------

    def asset_state(self, source_id: str, locator: str) -> Any:
        with self._read() as conn:
            return conn.execute(
                sa.select(assets).where(assets.c.source_id == source_id)
                .where(assets.c.locator == locator)
            ).first()

    def record_asset(
        self,
        lease: Lease,
        asset: AssetRecord,
        stored: list[StoredFinding] | None,
        events: list[tuple[str, dict[str, Any]]] | None = None,
        looked_for: set[str] | None = None,
        carried: bool = False,
    ) -> dict[str, Any]:
        """Persist one asset's outcome in one fenced transaction: the asset row,
        its findings (upserted by identity; retired-key rows rewritten to the
        active key), and any alert events. stored=None means the asset was not
        re-read (skipped or failed): its existing findings are carried forward.
        web W113: looked_for is the data types this read looked for (None: all). A finding of
        another type that the asset's last read held is carried forward, never taken as gone.
        gap T144: carried, this read goes on from the asset's last one (a log from its offset):
        every finding that read held is carried forward.
        Returns {"asset_id", "new_finding_ids", "new_keys"}; new_keys holds the
        (structural_path, entity, digest) of each newly inserted finding."""
        with self.engine.begin() as conn:
            self._fence(conn, lease)
            return self._record_asset(conn, lease, asset, stored, events, looked_for, carried)

    def _record_asset(self, conn: sa.Connection, lease: Lease, asset: AssetRecord,
                      stored: list[StoredFinding] | None,
                      events: list[tuple[str, dict[str, Any]]] | None,
                      looked_for: set[str] | None, carried: bool = False) -> dict[str, Any]:
        """record_asset's writes, in the caller's fenced transaction (gap T114: a task commit)."""
        now_run = lease.run_id
        if stored is not None and not carried and asset.metadata.get("read_in_parts") == 1:
            self._restart_read(conn, lease, asset.locator, looked_for)
        held_run = None
        if stored is not None and (looked_for is not None or carried):
            held_run = conn.execute(
                sa.select(assets.c.id, assets.c.last_scanned_run_id)
                .where(assets.c.source_id == lease.source_id)
                .where(assets.c.locator == asset.locator)).first()
        asset_id = self._upsert_asset(conn, lease, asset, scanned=stored is not None)
        if held_run is not None and held_run.last_scanned_run_id is not None:
            update = (findings.update()
                      .where(findings.c.asset_id == held_run.id)
                      .where(findings.c.last_seen_run_id == held_run.last_scanned_run_id))
            if not carried:
                update = update.where(findings.c.entity.notin_(sorted(looked_for or ())))
            conn.execute(update.values(last_seen_run_id=now_run))

        # The batched path, as uploads use it: one row per value with the highest score
        # of its occurrences (gap T48), and validation refreshed on every read.
        inserted: set[tuple[Any, ...]] = set()
        ids = self._upsert_findings(conn, asset_id, list(stored or []), now_run, inserted)
        new_ids = [ids[key] for key in sorted(inserted)]
        new_keys = {(path, entity, digest) for path, entity, _version, digest, _record in inserted}

        for kind, payload in events or []:
            self._enqueue(conn, now_run, kind, payload)
        return {"asset_id": asset_id, "new_finding_ids": new_ids, "new_keys": new_keys}

    @staticmethod
    def _restart_read(conn: sa.Connection, lease: Lease, locator: str,
                      looked_for: set[str] | None) -> None:
        """The first part of a read in parts that this run began before (a ledger task claimed
        again after its worker died; gap T114, T115): what the earlier attempt's parts found is
        no longer this read's until one of its parts sees it again, so the last part retires
        what none saw. Each such finding goes back to the run it was first seen in, or, first
        seen in the attempt, to RESTARTED_READ: never this run, whatever the coverage says."""
        prior = conn.execute(sa.select(assets.c.id).where(assets.c.source_id == lease.source_id)
                             .where(assets.c.locator == locator)
                             .where(assets.c.last_scanned_run_id == lease.run_id)).scalar()
        if prior is None:
            return
        update = (findings.update().where(findings.c.asset_id == prior)
                  .where(findings.c.last_seen_run_id == lease.run_id))
        if looked_for is not None:  # web W113: the other types were carried, never read
            update = update.where(findings.c.entity.in_(sorted(looked_for)))
        conn.execute(update.values(last_seen_run_id=sa.case(
            (findings.c.first_seen_run_id != lease.run_id, findings.c.first_seen_run_id),
            else_=RESTARTED_READ)))

    def _upsert_asset(self, conn: sa.Connection, lease: Lease, asset: AssetRecord, scanned: bool) -> str:
        existing = conn.execute(
            sa.select(assets.c.id).where(assets.c.source_id == lease.source_id)
            .where(assets.c.locator == asset.locator)
        ).first()
        values = dict(
            asset_digest=asset.asset_digest, scan_config_hash=asset.scan_config_hash,
            coverage=asset.coverage, tier=asset.tier, asset_metadata=asset.metadata,
            last_seen_run_id=lease.run_id, removed_run_id=None,
        )
        if scanned:
            values["last_scanned_run_id"] = lease.run_id
        if existing:
            conn.execute(assets.update().where(assets.c.id == existing.id).values(**values))
            return str(existing.id)
        asset_id = str(uuid.uuid4())
        conn.execute(assets.insert().values(
            id=asset_id, source_id=lease.source_id, locator=asset.locator, **values
        ))
        return asset_id

    def _upsert_finding(self, conn: sa.Connection, asset_id: str, item: StoredFinding,
                        run_id: str) -> tuple[str, str | None]:
        """Insert or refresh one finding. Returns (finding_id, new_id): new_id is
        the id when the finding was inserted, else None."""
        fp = item.fingerprint
        if fp is None:
            raise StoreError("finding_without_fingerprint")
        record_identity = item.record_identity
        record_digest = record_identity.digest if record_identity is not None else ""
        record_key_id = record_identity.key_id if record_identity is not None else ""
        record_digests = ([record_digest, *record_identity.retired.values()]
                          if record_identity is not None else [""])
        value_digests = [fp.digest, *fp.retired.values()]
        base = (
            (findings.c.asset_id == asset_id)
            & (findings.c.structural_path == item.structural_path)
            & (findings.c.entity == item.entity)
            & (findings.c.normalization_version == fp.normalization_version)
            & findings.c.record_identity_digest.in_(record_digests)
        )
        row = conn.execute(
            sa.select(findings.c.id, findings.c.detectors)
            .where(base & findings.c.value_digest.in_(value_digests))
        ).first()
        if row is not None:
            detectors = sorted(set(row.detectors) | {item.detector})
            conn.execute(findings.update().where(findings.c.id == row.id).values(
                value_digest=fp.digest, key_id=fp.key_id, detectors=detectors,
                record_identity_key_id=record_key_id,
                record_identity_digest=record_digest,
                internal_label=item.internal_label, last_seen_run_id=run_id, score=item.score,
                validation=item.validation,
            ))
            return str(row.id), None
        finding_id = str(uuid.uuid4())
        conn.execute(findings.insert().values(
            id=finding_id, asset_id=asset_id, structural_path=item.structural_path,
            entity=item.entity, normalization_version=fp.normalization_version,
            value_digest=fp.digest, key_id=fp.key_id,
            record_identity_key_id=record_key_id,
            record_identity_digest=record_digest, detectors=[item.detector],
            internal_label=item.internal_label, validation=item.validation,
            first_seen_run_id=run_id, last_seen_run_id=run_id, score=item.score,
        ))
        return finding_id, finding_id

    def _upsert_findings(self, conn: sa.Connection, asset_id: str, stored: list[StoredFinding],
                         run_id: str,
                         inserted: set[tuple[Any, ...]] | None = None) -> dict[tuple[Any, ...], str]:
        """_upsert_finding for a whole batch: one row per distinct value (detectors
        merged), existing rows read with one IN query per 500 digests, then bulk
        UPDATEs and INSERTs of at most FINDINGS_BATCH rows each (gap T119). A value
        only stored under a retired key (rare: after key rotation) takes the
        per-item path. Returns finding ids
        by _finding_key; `inserted` collects the keys of rows created here.
        A row's validation is refreshed on every read: a settled outcome of any
        occurrence wins over "needs review", so a rule change (RESOLUTION_VERSION)
        reaches findings already stored."""
        distinct: dict[tuple[Any, ...], tuple[StoredFinding, set[str]]] = {}
        scores: dict[tuple[Any, ...], float | None] = {}  # gap T48: the highest of the occurrences
        validations: dict[tuple[Any, ...], str] = {}
        for item in stored:
            if item.fingerprint is None:
                raise StoreError("finding_without_fingerprint")
            key = _finding_key(item)
            entry = distinct.setdefault(key, (item, set()))
            entry[1].add(item.detector)
            if item.score is not None:
                scores[key] = max(scores.get(key) or 0.0, item.score)
            if key not in validations or (_settled(item.validation)
                                          and not _settled(validations[key])):
                validations[key] = item.validation
        existing: dict[tuple[Any, ...], tuple[str, list[str]]] = {}
        digests = sorted({key[3] for key in distinct})
        for start in range(0, len(digests), 500):
            for row in conn.execute(
                sa.select(findings.c.id, findings.c.structural_path, findings.c.entity,
                          findings.c.normalization_version, findings.c.value_digest,
                          findings.c.record_identity_digest,
                          findings.c.detectors, findings.c.last_seen_run_id,
                          findings.c.score, findings.c.validation)
                .where(findings.c.asset_id == asset_id)
                .where(findings.c.value_digest.in_(digests[start:start + 500]))
            ).all():
                key = (row.structural_path, row.entity, row.normalization_version,
                       row.value_digest, row.record_identity_digest)
                existing[key] = (row.id, row.detectors)
                if row.last_seen_run_id == run_id and key in distinct:
                    # gap T115: seen in an earlier part of this read: one value, as one read
                    # would hold it (the highest score, a settled validation over review)
                    if row.score is not None:
                        scores[key] = max(scores.get(key) or 0.0, row.score)
                    if _settled(row.validation) and not _settled(validations[key]):
                        validations[key] = row.validation

        ids, updates, inserts = {}, [], []
        for key, (item, detectors) in distinct.items():
            fp = _fingerprint(item)
            record_identity = item.record_identity
            record_digest = record_identity.digest if record_identity is not None else ""
            record_key_id = record_identity.key_id if record_identity is not None else ""
            if key in existing:
                finding_id, old = existing[key]
                updates.append(dict(b_id=finding_id, value_digest=fp.digest, key_id=fp.key_id,
                                    record_identity_key_id=record_key_id,
                                    record_identity_digest=record_digest,
                                    detectors=sorted(set(old) | detectors),
                                    internal_label=item.internal_label, last_seen_run_id=run_id,
                                    score=scores.get(key), validation=validations[key]))
                ids[key] = finding_id
            elif fp.retired or (record_identity is not None and record_identity.retired):
                for detector in sorted(detectors):  # may rewrite a retired-key row
                    ids[key], new = self._upsert_finding(
                        conn, asset_id, item.model_copy(update={
                            "detector": detector, "score": scores.get(key),
                            "validation": validations[key]}), run_id)
                    if new and inserted is not None:
                        inserted.add(key)
            else:
                ids[key] = str(uuid.uuid4())
                inserts.append(dict(
                    id=ids[key], asset_id=asset_id, structural_path=item.structural_path,
                    entity=item.entity, normalization_version=fp.normalization_version,
                    value_digest=fp.digest, key_id=fp.key_id,
                    record_identity_key_id=record_key_id,
                    record_identity_digest=record_digest, detectors=sorted(detectors),
                    internal_label=item.internal_label, validation=validations[key],
                    first_seen_run_id=run_id, last_seen_run_id=run_id, score=scores.get(key)))
                if inserted is not None:
                    inserted.add(key)
        refresh = (findings.update().where(findings.c.id == sa.bindparam("b_id"))
                   .values(value_digest=sa.bindparam("value_digest"),
                           key_id=sa.bindparam("key_id"),
                           record_identity_key_id=sa.bindparam("record_identity_key_id"),
                           record_identity_digest=sa.bindparam("record_identity_digest"),
                           detectors=sa.bindparam("detectors"),
                           internal_label=sa.bindparam("internal_label"),
                           last_seen_run_id=sa.bindparam("last_seen_run_id"),
                           score=sa.bindparam("score"),
                           validation=sa.bindparam("validation")))
        for start in range(0, len(updates), FINDINGS_BATCH):  # gap T119
            conn.execute(refresh, updates[start:start + FINDINGS_BATCH])
        for start in range(0, len(inserts), FINDINGS_BATCH):
            conn.execute(findings.insert(), inserts[start:start + FINDINGS_BATCH])
        return ids

    def findings_for_source(self, source_id: str) -> list[Any]:
        with self._read() as conn:
            return list(conn.execute(
                sa.select(findings, assets.c.locator, assets.c.coverage,
                          suppressions.c.actor.label("suppressed_by"))
                .join(assets, findings.c.asset_id == assets.c.id)
                .join(sources, sources.c.id == assets.c.source_id)
                .outerjoin(suppressions, suppressions.c.finding_id == findings.c.id)
                .where(assets.c.source_id == source_id)
                .where(~sa.exists().where(source_revocations.c.name == sources.c.name))
                .order_by(assets.c.locator, findings.c.structural_path, findings.c.entity)
            ).all())

    def assets_for_source(self, source_id: str) -> list[Any]:
        with self._read() as conn:
            return list(conn.execute(
                sa.select(assets).join(sources, sources.c.id == assets.c.source_id)
                .where(assets.c.source_id == source_id)
                .where(~sa.exists().where(source_revocations.c.name == sources.c.name))
                .order_by(assets.c.locator)
            ).all())

    def count_runs(self, source_id: str, statuses: tuple[str, ...]) -> int:
        with self._read() as conn:
            return conn.execute(
                sa.select(sa.func.count()).select_from(runs)
                .where(runs.c.source_id == source_id).where(runs.c.status.in_(statuses))
            ).scalar_one()

    def last_run_started_ms(self, source_id: str) -> int | None:
        """Start time of the source's latest full run attempt (any status). A
        run of changed files only (CHANGES_STATUSES) is not one: it must not
        push back the next full listing."""
        with self._read() as conn:
            return conn.execute(
                sa.select(sa.func.max(runs.c.started_ms)).where(runs.c.source_id == source_id)
                .where(runs.c.status.notin_(CHANGES_STATUSES))
                # Also a changes run that failed, was skipped or was superseded.
                .where(sa.or_(runs.c.kind.is_(None), runs.c.kind != "changes"))
            ).scalar_one()

    def source_busy(self, source_id: str, stale_after_ms: int) -> bool:
        """gap T129: a live run holds the source (its lease beaten within stale_after_ms): a plain
        run of another process, or a ledger run its workers are reading."""
        with self._read() as conn:
            row = conn.execute(sa.select(leases.c.holder_run_id, leases.c.heartbeat_ms)
                               .where(leases.c.source_id == source_id)).first()
        return (row is not None and row.holder_run_id is not None and row.heartbeat_ms is not None
                and self.clock() - row.heartbeat_ms <= stale_after_ms)

    def last_changes_started_ms(self, source_id: str) -> int | None:
        """gap T117 S9c: start time of the source's latest changes run (any status)."""
        with self._read() as conn:
            return conn.execute(
                sa.select(sa.func.max(runs.c.started_ms)).where(runs.c.source_id == source_id)
                .where(sa.or_(runs.c.kind == "changes", runs.c.status.in_(CHANGES_STATUSES)))
            ).scalar_one()

    def asset_entities(self, asset_id: str) -> set[str]:
        """Entities the asset's latest read found (not ones a later full read no
        longer found, which stay in the table as not_detected)."""
        with self._read() as conn:
            return set(conn.execute(
                sa.select(findings.c.entity).distinct()
                .select_from(findings.join(assets, findings.c.asset_id == assets.c.id))
                .where(findings.c.asset_id == asset_id)
                .where(findings.c.last_seen_run_id == assets.c.last_scanned_run_id)
            ).scalars())

    def asset_has_entity(self, asset_id: str, entity: str) -> bool:
        with self._read() as conn:
            return conn.execute(
                sa.select(findings.c.id).where(findings.c.asset_id == asset_id)
                .where(findings.c.entity == entity).limit(1)
            ).first() is not None

    def pending_event_count(self, source_id: str) -> int:
        with self._read() as conn:
            return conn.execute(
                sa.select(sa.func.count()).select_from(alert_events)
                .where(alert_events.c.status.in_(("pending", "claimed")))
                .where(alert_events.c.run_id.in_(
                    sa.select(runs.c.id).where(runs.c.source_id == source_id)
                ))
            ).scalar_one()

    def run(self, run_id: str) -> Any:
        with self._read() as conn:
            return conn.execute(sa.select(runs).where(runs.c.id == run_id)).one()

    # --- diff and suppressions ---------------------------------------------------

    def suppressed_findings(self, source_id: str, validation: str) -> list[dict[str, Any]]:
        """gap T28d2: findings of a source, with this validation, that a reviewer currently
        marks as false positives. Identity only (no value is stored)."""
        with self._read() as conn:
            rows = conn.execute(
                sa.select(findings.c.id, assets.c.locator, findings.c.structural_path,
                          findings.c.entity, findings.c.value_digest, findings.c.key_id)
                .join(assets, assets.c.id == findings.c.asset_id)
                .join(suppressions, suppressions.c.finding_id == findings.c.id)
                .where(assets.c.source_id == source_id)
                .where(findings.c.validation == validation)).all()
        return [dict(r._mapping) for r in rows]

    def source_id(self, name: str) -> str | None:
        with self._read() as conn:
            return conn.execute(
                sa.select(sources.c.id).where(sources.c.name == name)
                .where(~sa.exists().where(source_revocations.c.name == name))
            ).scalar_one_or_none()

    def latest_run(self, source_id: str, statuses: tuple[str, ...] | None = None) -> Any:
        """The source's newest run, optionally among the given statuses. A run
        skipped because the source was locked is not a run of the source."""
        query = (sa.select(runs).where(runs.c.source_id == source_id)
                 .where(runs.c.status != "skipped_locked")
                 .order_by(runs.c.started_ms.desc()).limit(1))
        if statuses is not None:
            query = query.where(runs.c.status.in_(statuses))
        with self._read() as conn:
            return conn.execute(query).first()

    def runs_for_source(self, source_id: str, limit: int) -> list[Any]:
        """The source's runs, newest first (every status, for `privacy-scan runs`)."""
        with self._read() as conn:
            return list(conn.execute(
                sa.select(runs).join(sources, sources.c.id == runs.c.source_id)
                .where(runs.c.source_id == source_id)
                .where(~sa.exists().where(source_revocations.c.name == sources.c.name))
                .order_by(runs.c.started_ms.desc()).limit(limit)
            ).all())

    def unlisted_asset_ids(self, source_id: str) -> set[str]:
        """Assets the source did not list in its latest run that listed assets
        (completed or partial), and those a change feed reported gone since (gap T117 S9c).
        A failed run lists nothing, so an unreachable source never makes its assets look gone."""
        listing = ("completed", "partial")
        seen = runs.alias("seen")
        with self._read() as conn:
            latest: int | None = conn.execute(
                sa.select(sa.func.max(runs.c.started_ms))
                .where(runs.c.source_id == source_id).where(runs.c.status.in_(listing))
            ).scalar_one()
            removed: set[str] = set(conn.execute(  # gap T117 S9c: a change feed said it is gone
                sa.select(assets.c.id).where(assets.c.source_id == source_id)
                .where(assets.c.removed_run_id.is_not(None))).scalars())
            if latest is None:
                return removed
            return removed | set(conn.execute(
                sa.select(assets.c.id)
                .join(seen, seen.c.id == assets.c.last_seen_run_id)
                .where(assets.c.source_id == source_id)
                .where(seen.c.started_ms < latest)
            ).scalars())

    # web W26 (PRD V4): the Overview's figures for scheduled sources
    def _count_sources(self, conn: sa.Connection, ids: list[str]) -> dict[str, dict[str, Any]]:
        """Each source's figures, counted from its findings: how many assets it has read, the
        values its latest read found per data type and tier, without suppressed ones and without
        assets the latest listing no longer names (web K15: values per location), and the same
        values by when the read that first found them ended (web W129)."""
        listing = ("completed", "partial")
        seen = runs.alias("seen")
        listed = runs.alias("listed")
        latest_listing = (sa.select(sa.func.max(listed.c.started_ms))
                          .where(listed.c.source_id == assets.c.source_id)
                          .where(listed.c.status.in_(listing)).scalar_subquery())
        scanned_rows: Any = conn.execute(
            sa.select(assets.c.source_id, sa.func.count())
            .where(assets.c.source_id.in_(ids))
            .where(assets.c.last_scanned_run_id.is_not(None))
            .group_by(assets.c.source_id)).all()
        counts: Any = conn.execute(
            sa.select(assets.c.source_id, findings.c.entity, findings.c.internal_label,
                      sa.func.count())
            .join(assets, findings.c.asset_id == assets.c.id)
            .join(seen, seen.c.id == assets.c.last_seen_run_id)
            .where(assets.c.source_id.in_(ids))
            .where(findings.c.last_seen_run_id == assets.c.last_scanned_run_id)
            .where(sa.or_(latest_listing.is_(None), seen.c.started_ms >= latest_listing))
            .where(assets.c.removed_run_id.is_(None))
            .where(~sa.exists().where(suppressions.c.finding_id == findings.c.id))
            .group_by(assets.c.source_id, findings.c.entity,
                      findings.c.internal_label)).all()
        first = runs.alias("first")
        first_ms = sa.func.coalesce(first.c.finished_ms, first.c.started_ms)
        firsts: Any = conn.execute(
            sa.select(assets.c.source_id, first_ms, sa.func.count())
            .join(assets, findings.c.asset_id == assets.c.id)
            .join(seen, seen.c.id == assets.c.last_seen_run_id)
            .join(first, first.c.id == findings.c.first_seen_run_id)
            .where(assets.c.source_id.in_(ids))
            .where(findings.c.last_seen_run_id == assets.c.last_scanned_run_id)
            .where(sa.or_(latest_listing.is_(None), seen.c.started_ms >= latest_listing))
            .where(assets.c.removed_run_id.is_(None))
            .where(~sa.exists().where(suppressions.c.finding_id == findings.c.id))
            .group_by(assets.c.source_id, first_ms)).all()
        out: dict[str, dict[str, Any]] = {
            i: {"assets_scanned": 0, "findings": [], "first_seen": []} for i in ids}
        for source_id, count in scanned_rows:
            out[str(source_id)]["assets_scanned"] = int(count)
        for source_id, entity, tier, count in sorted(counts, key=lambda r: (r[0], r[1], r[2])):
            out[str(source_id)]["findings"].append(
                {"entity": entity, "tier": tier, "count": int(count)})
        for source_id, ms, count in sorted(firsts, key=lambda r: (r[0], r[1])):
            out[str(source_id)]["first_seen"].append({"ms": int(ms), "count": int(count)})
        return out

    def _keep_summaries(self, conn: sa.Connection, ids: list[str]) -> dict[str, dict[str, Any]]:
        """gap T131: the sources' figures counted now and kept, in the caller's transaction (a
        run's end, a reviewer's mark), so readers take one row per source."""
        ids = sorted(set(ids))
        if not ids:
            return {}
        if self.engine.dialect.name == "postgresql":
            # one writer at a time per source (rows locked in id order): else a writer that
            # counted first could commit last, and its older figures stay (SQLite writes one
            # transaction at a time already)
            conn.execute(sa.select(sources.c.id).where(sources.c.id.in_(ids))
                         .order_by(sources.c.id).with_for_update())
        counted = self._count_sources(conn, ids)
        now = self.clock()
        # One upsert, not a delete then an insert: two writers keeping one source's figures at
        # once (a run's end and a reviewer's mark) would both insert, and the second fail.
        insert: Any
        if self.engine.dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert
        statement = insert(source_summaries).values(
            [{"source_id": i, "computed_ms": now, **counted[i]} for i in ids])
        conn.execute(statement.on_conflict_do_update(
            index_elements=[source_summaries.c.source_id],
            set_={name: statement.excluded[name] for name in
                  ("assets_scanned", "findings", "first_seen", "computed_ms")}))
        return counted

    def _keep_summaries_of_findings(self, conn: sa.Connection, finding_ids: list[Any]) -> None:
        """gap T131: a reviewer's mark on findings changes their sources' figures."""
        if not finding_ids:
            return
        found: Any = conn.execute(
            sa.select(assets.c.source_id).distinct()
            .join(findings, findings.c.asset_id == assets.c.id)
            .join(sources, sources.c.id == assets.c.source_id)
            .where(findings.c.id.in_(finding_ids)).where(sources.c.kind != "upload")).scalars()
        self._keep_summaries(conn, [str(r) for r in found])

    def scheduled_sources(self) -> list[dict[str, Any]]:
        """Every source a scan job owns (not an upload's), with its latest run (status,
        error code, times), latest fully completed read time, latest explicit connection-test
        outcome/time, how many assets it has read, and the values its latest read
        found per data type and tier, without suppressed ones and without assets the
        latest listing no longer names. Counts only: values per location (web K15).
        web W129: first_seen, the same values by when the read that first found them ended.
        gap T131: the figures are those kept when the source's latest run ended or a reviewer's
        mark last changed them (figures_ms); a run in progress changes them only when it ends.
        A source with none kept yet is counted once and kept."""
        with self._read() as conn:
            rows = conn.execute(sa.select(sources).where(sources.c.kind != "upload")
                                .where(~sa.exists().where(source_revocations.c.name == sources.c.name))
                                .order_by(sources.c.name)).all()
            ids = [r.id for r in rows]
            if not ids:
                return []
            names = {r.id: r.name for r in rows}
            kept = {r.source_id: r for r in conn.execute(
                sa.select(source_summaries).where(source_summaries.c.source_id.in_(ids)))}
            latest: dict[str, dict[str, Any] | None] = dict.fromkeys(ids)
            latest_tests: dict[str, dict[str, Any] | None] = dict.fromkeys(ids)
            latest_successful_reads: dict[str, int | None] = dict.fromkeys(ids)
            recent_runs = sa.select(
                runs.c.source_id, runs.c.status, runs.c.error_code, runs.c.started_ms,
                runs.c.finished_ms, runs.c.kind, runs.c.job_snapshot,
                sa.func.row_number().over(
                    partition_by=runs.c.source_id,
                    order_by=(runs.c.started_ms.desc(), runs.c.id.desc())).label("rank"),
            ).where(runs.c.source_id.in_(ids)).where(runs.c.status != "skipped_locked").subquery()
            run_rows = conn.execute(sa.select(recent_runs).where(recent_runs.c.rank == 1)).all()
            for run in run_rows:
                # web W22: only the schedule from the job the run used; never its paths,
                # hosts or secret-file names.
                job = run.job_snapshot if isinstance(run.job_snapshot, dict) else {}
                latest[run.source_id] = {
                    "status": run.status, "error_code": run.error_code,
                    "started_ms": run.started_ms, "finished_ms": run.finished_ms,
                    "kind": run.kind,
                    "schedule": {key: job.get(key) for key in SCHEDULE_FIELDS}}
            successful_rows = conn.execute(
                sa.select(runs.c.source_id, sa.func.max(runs.c.finished_ms).label("finished_ms"))
                .where(runs.c.source_id.in_(ids)).where(runs.c.status == "completed")
                .group_by(runs.c.source_id)).all()
            latest_successful_reads.update({r.source_id: r.finished_ms for r in successful_rows})
            recent_tests = (sa.select(
                source_events.c.name, source_events.c.outcome, source_events.c.created_ms,
                sa.func.row_number().over(
                    partition_by=source_events.c.name,
                    order_by=(source_events.c.id.desc())).label("rank"),
            ).where(source_events.c.name.in_(list(names.values())))
                .where(source_events.c.action == "tested").subquery())
            test_rows = conn.execute(sa.select(recent_tests).where(recent_tests.c.rank == 1)).all()
            source_id_by_name = {name: source_id for source_id, name in names.items()}
            for test_event in test_rows:
                latest_tests[source_id_by_name[test_event.name]] = {
                    "ok": test_event.outcome == "ok", "created_ms": test_event.created_ms}
        figures: dict[str, dict[str, Any]] = {
            i: {"assets_scanned": r.assets_scanned, "findings": r.findings,
                "first_seen": r.first_seen, "figures_ms": r.computed_ms} for i, r in kept.items()}
        missing = [i for i in ids if i not in kept]
        if missing:  # gap T131: a store from before migration 0044, or a source never ended
            now = self.clock()
            with self.engine.begin() as conn:
                for i, counted in self._keep_summaries(conn, missing).items():
                    figures[i] = {**counted, "figures_ms": now}
        return [{"id": r.id, "name": r.name, "kind": r.kind, "created_ms": r.created_ms,
                 "latest_run": latest[r.id], "latest_test": latest_tests[r.id],
                 "last_completed_ms": latest_successful_reads[r.id],
                 **figures[r.id]} for r in rows]

    # web W25: the Findings page's rows for scheduled sources
    @staticmethod
    def _source_findings_of(*columns: Any, text: str = "",
                            names: dict[str, str] | None = None) -> Any:
        """The findings source_findings lists, as a select of `columns`: every finding of a
        scheduled source that its latest read found (assets the latest listing no longer names
        left out). text: lower-case words a row's source name, masked locator and data type name
        (names, entity -> name) must hold, as the Findings page's search (gap T121)."""
        listing = ("completed", "partial")
        seen, listed = runs.alias("seen"), runs.alias("listed")
        latest_listing = (sa.select(sa.func.max(listed.c.started_ms))
                          .where(listed.c.source_id == assets.c.source_id)
                          .where(listed.c.status.in_(listing)).scalar_subquery())
        query = (sa.select(*columns)
                 .join(assets, findings.c.asset_id == assets.c.id)
                 .join(sources, sources.c.id == assets.c.source_id)
                 .join(seen, seen.c.id == assets.c.last_seen_run_id)
                 .outerjoin(suppressions, suppressions.c.finding_id == findings.c.id)
                 .where(sources.c.kind != "upload")
                 .where(~sa.exists().where(source_revocations.c.name == sources.c.name))
                 .where(findings.c.last_seen_run_id == assets.c.last_scanned_run_id)
                 .where(sa.or_(latest_listing.is_(None), seen.c.started_ms >= latest_listing))
                 .where(assets.c.removed_run_id.is_(None)))
        if text:
            type_name = sa.case({e: n.lower() for e, n in (names or {}).items()},
                                value=findings.c.entity, else_=sa.func.lower(findings.c.entity)) \
                if names else sa.func.lower(findings.c.entity)
            haystack = sa.func.lower(sources.c.name) + " " + sa.func.lower(assets.c.locator) \
                + " " + type_name
            escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            query = query.where(haystack.like(f"%{escaped}%", escape="\\"))
        return query

    def source_findings(self, *, text: str = "", names: dict[str, str] | None = None,
                        entities: list[str] | None = None, source_id: str | None = None,
                        suppressed: bool | None = None, finding_id: str | None = None,
                        offset: int = 0, limit: int | None = None,
                        after: str | None = None) -> list[dict[str, Any]]:
        """The scheduled sources' findings (_source_findings_of), with the source, the masked
        locator, when each was first seen and any reviewer's Not Sensitive mark, newest first.
        Identity and counts only. gap T121 (infra R36, T10): filtered and paged here, so a page
        reads one page of rows however many findings there are. after (gap T132, infra T10):
        a finding's id; only the rows after it in this order, whatever the filters, so a deep page
        costs what the first does and a row marked or found meanwhile shifts no page. An id
        that is no longer a finding raises LookupError."""
        first = runs.alias("first")
        query = (self._source_findings_of(
            findings.c.id, findings.c.entity, findings.c.score, findings.c.structural_path,
            findings.c.validation, findings.c.detectors, assets.c.locator, assets.c.coverage,
            sources.c.id.label("source_id"), sources.c.name.label("source_name"),
            sources.c.kind.label("source_kind"), first.c.started_ms.label("first_seen_ms"),
            suppressions.c.actor.label("suppressed_by"),
            suppressions.c.reason.label("suppressed_reason"),
            suppressions.c.created_ms.label("suppressed_ms"), text=text, names=names)
            .join(first, first.c.id == findings.c.first_seen_run_id))
        if entities is not None:
            query = query.where(findings.c.entity.in_(entities))
        if source_id is not None:
            query = query.where(sources.c.id == source_id)
        if suppressed is not None:
            query = query.where(suppressions.c.finding_id.isnot(None) if suppressed
                                else suppressions.c.finding_id.is_(None))
        if finding_id is not None:
            query = query.where(findings.c.id == finding_id)
        query = query.order_by(first.c.started_ms.desc(), assets.c.locator,
                               findings.c.structural_path, findings.c.entity, findings.c.id)
        if offset:
            query = query.offset(offset)
        if limit is not None:
            query = query.limit(limit)
        with self._read() as conn:
            if after is not None:  # gap T132: keyset, (newest first, then the rest ascending)
                mark = conn.execute(
                    sa.select(first.c.started_ms, assets.c.locator, findings.c.structural_path,
                              findings.c.entity, findings.c.id)
                    .join(assets, findings.c.asset_id == assets.c.id)
                    .join(first, first.c.id == findings.c.first_seen_run_id)
                    .where(findings.c.id == after)).first()
                if mark is None:
                    raise LookupError("after_not_found")
                rest = sa.tuple_(assets.c.locator, findings.c.structural_path, findings.c.entity,
                                 findings.c.id)
                query = query.where(sa.or_(
                    first.c.started_ms < mark[0],
                    sa.and_(first.c.started_ms == mark[0],
                            rest > sa.tuple_(*(sa.literal(v) for v in mark[1:])))))
            return [dict(r._mapping) for r in conn.execute(query).all()]

    def source_finding_groups(self, *, text: str = "",
                              names: dict[str, str] | None = None) -> list[dict[str, Any]]:
        """gap T121: the same findings counted in the database by data type, source and Not
        Sensitive mark, so the Findings page's counts never load the rows."""
        suppressed = suppressions.c.finding_id.isnot(None)
        query = (self._source_findings_of(
            findings.c.entity, sources.c.id.label("source_id"), sources.c.name.label("source_name"),
            suppressed.label("suppressed"), sa.func.count().label("count"), text=text, names=names)
            .group_by(findings.c.entity, sources.c.id, sources.c.name, suppressed))
        with self._read() as conn:
            return [{**dict(r._mapping), "suppressed": bool(r.suppressed)}
                    for r in conn.execute(query).all()]

    # --- web W62: the Data Inventory's reads ----------------------------------------
    @staticmethod
    def _listed_now() -> Any:
        """Assets the source's latest listing still names (as source_findings): seen in or
        after its latest completed or partial run, or every asset before any such run; never one
        a change feed reported gone since (gap T117 S9c)."""
        listed, seen = runs.alias("inv_listed"), runs.alias("inv_seen")
        latest_listing = (sa.select(sa.func.max(listed.c.started_ms))
                          .where(listed.c.source_id == assets.c.source_id)
                          .where(listed.c.status.in_(("completed", "partial"))).scalar_subquery())
        seen_ms = (sa.select(seen.c.started_ms).where(seen.c.id == assets.c.last_seen_run_id)
                   .scalar_subquery())
        return sa.and_(sa.or_(latest_listing.is_(None), seen_ms >= latest_listing),
                       assets.c.removed_run_id.is_(None))  # gap T117 S9c

    def inventory_finding_counts(self, source_id: str | None = None,
                                 by_asset: bool = False) -> list[dict[str, Any]]:
        """Findings that still stand, counted per source (or per asset of one source) and per
        data type, internal label, whether the latest read found it (current) and whether a
        reviewer marked it not sensitive. A finding stands when its asset is in the latest
        listing and it is current or its asset's latest read was incomplete (unverified, as
        jobs/diff.finding_status); a complete read that no longer finds it drops it."""
        current = (findings.c.last_seen_run_id == assets.c.last_scanned_run_id)
        suppressed = sa.exists().where(suppressions.c.finding_id == findings.c.id)
        current_flag = sa.case((current, 1), else_=0).label("current")
        suppressed_flag = sa.case((suppressed, 1), else_=0).label("suppressed")
        keys: list[Any] = [assets.c.source_id]
        if by_asset:
            keys.append(assets.c.id.label("asset_id"))
        query = (sa.select(*keys, findings.c.entity, findings.c.internal_label, current_flag,
                           suppressed_flag, sa.func.count().label("count"))
                 .join(assets, findings.c.asset_id == assets.c.id)
                 .join(sources, sources.c.id == assets.c.source_id)
                 .where(sources.c.kind != "upload")
                 .where(~sa.exists().where(source_revocations.c.name == sources.c.name))
                 .where(self._listed_now())
                 .where(sa.or_(current, assets.c.coverage.notin_(COMPLETE_COVERAGES)))
                 .group_by(*keys, findings.c.entity, findings.c.internal_label, current_flag,
                           suppressed_flag))
        if source_id is not None:
            query = query.where(assets.c.source_id == source_id)
        with self._read() as conn:
            rows = [dict(r._mapping) for r in conn.execute(query).all()]
        return [{**row, "current": bool(row["current"]), "suppressed": bool(row["suppressed"]),
                 "count": int(row["count"])} for row in rows]

    def inventory_coverage(self) -> list[dict[str, Any]]:
        """Per scheduled source and coverage class (complete, sampled, metadata_only, failed,
        partial): how many listed assets, and their newest and oldest read (the finish of the
        run that last read them)."""
        read = runs.alias("inv_read")
        klass = sa.case(
            (assets.c.coverage.in_(COMPLETE_COVERAGES), "complete"),
            (assets.c.coverage.like("sampled:%"), "sampled"),
            (assets.c.coverage == "metadata_only", "metadata_only"),
            (assets.c.coverage.like("failed:%"), "failed"),
            else_="partial").label("coverage_class")
        read_ms = sa.func.coalesce(read.c.finished_ms, read.c.started_ms)
        query = (sa.select(assets.c.source_id, klass, sa.func.count().label("count"),
                           sa.func.max(read_ms).label("newest_ms"),
                           sa.func.min(read_ms).label("oldest_ms"))
                 .join(sources, sources.c.id == assets.c.source_id)
                 .outerjoin(read, read.c.id == assets.c.last_scanned_run_id)
                 .where(sources.c.kind != "upload")
                 .where(~sa.exists().where(source_revocations.c.name == sources.c.name))
                 .where(self._listed_now())
                 .group_by(assets.c.source_id, klass))
        with self._read() as conn:
            return [dict(r._mapping) for r in conn.execute(query).all()]

    def inventory_upload_files(self) -> list[dict[str, Any]]:
        """web W114: every file of the upload scans past their draft, newest scan first: masked
        name, extension, size, coverage and findings count, with its scan's id and name. Names
        and counts only; the Data Inventory lists them apart from the sources (web K15)."""
        query = (sa.select(scan_files.c.id, scan_files.c.display_name, scan_files.c.extension,
                           scan_files.c.size_bytes, scan_files.c.stage, scan_files.c.coverage,
                           scan_files.c.findings_count, scan_files.c.finished_ms,
                           scans.c.id.label("scan_id"), scans.c.name.label("scan_name"))
                 .join(scans, scans.c.id == scan_files.c.scan_id)
                 .where(scans.c.state != "draft")
                 .order_by(scans.c.created_ms.desc(), scan_files.c.ordinal))
        with self._read() as conn:
            return [dict(r._mapping) for r in conn.execute(query).all()]

    def inventory_upload_type_counts(self) -> dict[str, dict[str, int]]:
        """web W132: each uploaded file's items by data type, in its latest run (scan_files.run_id),
        for the scans past their draft. Counts only; never a value."""
        query = (sa.select(occurrences.c.scan_file_id, occurrences.c.entity, sa.func.count())
                 .join(scan_files, sa.and_(scan_files.c.id == occurrences.c.scan_file_id,
                                           scan_files.c.run_id == occurrences.c.run_id))
                 .join(scans, scans.c.id == scan_files.c.scan_id)
                 .where(scans.c.state != "draft")
                 .group_by(occurrences.c.scan_file_id, occurrences.c.entity))
        out: dict[str, dict[str, int]] = {}
        with self._read() as conn:
            for row in conn.execute(query).all():
                out.setdefault(str(row[0]), {})[str(row[1])] = int(row[2])
        return out

    def inventory_assets(self, source_id: str) -> list[dict[str, Any]]:
        """One source's listed assets: id, masked locator, coverage, metadata, when its latest
        read finished and that read's run (web W131). Identity and counts only; never a value."""
        read = runs.alias("inv_read")
        query = (sa.select(assets.c.id, assets.c.locator, assets.c.coverage,
                           assets.c.asset_metadata, assets.c.last_scanned_run_id.label("run_id"),
                           sa.func.coalesce(read.c.finished_ms, read.c.started_ms).label("read_ms"))
                 .join(sources, sources.c.id == assets.c.source_id)
                 .outerjoin(read, read.c.id == assets.c.last_scanned_run_id)
                 .where(assets.c.source_id == source_id)
                 .where(~sa.exists().where(source_revocations.c.name == sources.c.name))
                 .where(self._listed_now())
                 .order_by(assets.c.locator))
        with self._read() as conn:
            return [dict(r._mapping) for r in conn.execute(query).all()]

    def deleted_sources(self) -> dict[str, int]:
        """web W62: source name -> when its definition was last deleted (a "deleted" source
        event). Job-file sources leave no such event."""
        query = (sa.select(source_events.c.name, sa.func.max(source_events.c.created_ms))
                 .where(source_events.c.action == "deleted").group_by(source_events.c.name))
        with self._read() as conn:
            return {str(row[0]): int(row[1]) for row in conn.execute(query).all()}

    def latest_finished_runs(self) -> dict[str, str]:
        """web W62: each scheduled source's newest finished run id (any outcome), the key of the
        inventory's per-source caches: a new finished run replaces them."""
        newest = (sa.select(runs.c.source_id, sa.func.max(runs.c.started_ms).label("started"))
                  .join(sources, sources.c.id == runs.c.source_id)
                  .where(~sa.exists().where(source_revocations.c.name == sources.c.name))
                  .where(runs.c.finished_ms.is_not(None)).group_by(runs.c.source_id).subquery())
        query = (sa.select(runs.c.source_id, runs.c.id)
                 .join(newest, sa.and_(newest.c.source_id == runs.c.source_id,
                                       newest.c.started == runs.c.started_ms))
                 .where(runs.c.finished_ms.is_not(None)))
        with self._read() as conn:
            return {str(r.source_id): str(r.id) for r in conn.execute(query).all()}

    def inventory_name_candidates(self, source_id: str | None = None) -> list[dict[str, Any]]:
        """Data types that metadata-only assets' column names suggest (name_based_candidates):
        (source_id, asset_id, entity), never a detection."""
        query = (sa.select(assets.c.source_id, assets.c.id, assets.c.asset_metadata)
                 .join(sources, sources.c.id == assets.c.source_id)
                 .where(sources.c.kind != "upload")
                 .where(~sa.exists().where(source_revocations.c.name == sources.c.name))
                 .where(assets.c.coverage == "metadata_only")
                 .where(self._listed_now()))
        if source_id is not None:
            query = query.where(assets.c.source_id == source_id)
        with self._read() as conn:
            rows = conn.execute(query).all()
        out = []
        for r in rows:
            entities = {c.get("entity") for c in (r.asset_metadata or {}).get("name_based_candidates", [])
                        if isinstance(c, dict)}
            out += [{"source_id": r.source_id, "asset_id": r.id, "entity": e}
                    for e in sorted(e for e in entities if isinstance(e, str))]
        return out

    # web W25: the Findings page's rows for one upload scan
    def upload_occurrences(self, scan_id: str, approval_id: str | None) -> list[dict[str, Any]]:
        """A scan's current occurrences with their file, shape, score and the decision the
        given approval made for each (None when it doesn't cover it), as outcome_counts
        counts them. Positions and shapes only; never a value."""
        return self.upload_occurrences_of({scan_id: approval_id}).get(scan_id, [])

    def upload_occurrences_of(self, approvals_by_scan: dict[str, str | None],
                              limit: int | None = None) -> dict[str, list[dict[str, Any]]]:
        """web W135: upload_occurrences for many scans, by scan id, each scan's in file order
        then place. limit: at most that many rows in all, taken in the order the scans are
        given (the Findings page's cap), the last scan's cut where the cap falls."""
        kept = kept_because()
        out: dict[str, list[dict[str, Any]]] = {}
        left = limit
        with self._read() as conn:
            for chunk in _chunks(list(approvals_by_scan)):
                if left is not None and left <= 0:
                    break
                approved = [a for a in (approvals_by_scan[s] for s in chunk) if a]
                rows = conn.execute(
                    sa.select(scan_files.c.scan_id, occurrences.c.id, occurrences.c.scan_file_id,
                              occurrences.c.entity, occurrences.c.shape, occurrences.c.locus,
                              occurrences.c.detectors, occurrences.c.validation, findings.c.score,
                              scan_files.c.display_name.label("file_name"),
                              scan_files.c.finished_ms.label("file_finished_ms"),
                              approval_items.c.decision.label("approved_decision"),
                              approval_items.c.style.label("approved_style"),
                              kept.label("kept"))
                    .join(scan_files, scan_files.c.id == occurrences.c.scan_file_id)
                    .join(findings, findings.c.id == occurrences.c.finding_id)
                    .outerjoin(approval_items, self._approved_item(approved))
                    .where(scan_files.c.scan_id.in_(chunk))
                    .where(occurrences.c.run_id == scan_files.c.run_id)
                    # review fix (web W135): in the order given, so the cap is a SQL LIMIT
                    # and the database never sends rows past it
                    .order_by(sa.case({s: i for i, s in enumerate(chunk)},
                                      value=scan_files.c.scan_id),
                              scan_files.c.ordinal, occurrences.c.locus,
                              occurrences.c.locus_start)
                    .limit(left)).all()
                by_scan: dict[str, list[dict[str, Any]]] = {}
                for r in rows:
                    row = dict(r._mapping)
                    by_scan.setdefault(row.pop("scan_id"), []).append(row)
                for scan_id in chunk:  # the order given, so a cap cuts the oldest scans
                    found = by_scan.get(scan_id)
                    if not found:
                        continue
                    if left is not None:
                        found = found[:left]
                        left -= len(found)
                    out[scan_id] = found
                    if left is not None and left <= 0:
                        break
        return out

    def occurrence_decisions(self, scan_id: str, occurrence_id: str) -> list[dict[str, Any]]:
        """web W25: every decision set or cleared on one finding, oldest first (no values)."""
        with self._read() as conn:
            rows = conn.execute(
                sa.select(decision_events.c.action, decision_events.c.decision,
                          decision_events.c.actor, decision_events.c.created_ms)
                .where(decision_events.c.scan_id == scan_id)
                .where(decision_events.c.occurrence_id == occurrence_id)
                .order_by(decision_events.c.id)).all()
        return [dict(r._mapping) for r in rows]

    # web W21: generated reports
    def add_report(self, kind: str, title: str, params: dict[str, Any], fmt: str, rows: int,
                   content: str, actor: str) -> dict[str, Any]:
        row = {"id": str(uuid.uuid4()), "kind": kind, "title": title, "params": params,
               "format": fmt, "rows": rows, "size_bytes": len(content.encode()),
               "content": content, "created_by": actor, "created_ms": self.clock()}
        with self.engine.begin() as conn:
            conn.execute(reports.insert().values(**row))
        return {k: v for k, v in row.items() if k != "content"}

    def list_reports(self, limit: int = 200) -> list[dict[str, Any]]:
        """Newest first, without their content."""
        columns = [c for c in reports.c if c.name != "content"]
        with self._read() as conn:
            rows = conn.execute(sa.select(*columns).order_by(reports.c.created_ms.desc())
                                .limit(limit)).all()
        return [dict(r._mapping) for r in rows]

    def report(self, report_id: str) -> dict[str, Any] | None:
        with self._read() as conn:
            row = conn.execute(sa.select(reports).where(reports.c.id == report_id)).first()
        return dict(row._mapping) if row else None

    # gap T59: folder sources kept here, run by the upload worker; web W24: and sources of
    # any kind saved in the UI, with their encrypted credentials (jobs/saved.py).
    def add_folder_source(self, name: str, root: str, interval_minutes: int | None,
                          actor: str, scan_now: bool) -> dict[str, Any]:
        """A new folder source; source_name_taken when any source (from a job file too)
        already has the name."""
        return self.add_saved_source(name, "fs", interval_minutes, actor, scan_now, root=root)

    def add_saved_source(self, name: str, kind: str, interval_minutes: int | None, actor: str,
                         scan_now: bool, *, root: str | None = None,
                         settings: dict[str, Any] | None = None,
                         credentials: bytes | None = None,
                         schedule: dict[str, Any] | None = None) -> dict[str, Any]:
        """A new saved source (web W24); source_name_taken when any source (from a job file
        too) already has the name, source_name_has_history when that is a deleted source that
        ran (sap R18), source_revoked when it was revoked. Recorded in source_events."""
        now = self.clock()
        row = {"name": name, "kind": kind, "root": root, "settings": settings,
               "credentials": credentials,
               "credentials_set_by": actor if credentials is not None else None,
               "credentials_set_ms": now if credentials is not None else None,
               "interval_minutes": interval_minutes, "created_by": actor, "created_ms": now,
               "schedule": _stamped(None, schedule, now),  # web W93
               "requested_by": actor if scan_now else None,
               "requested_ms": now if scan_now else None, "last_attempt_ms": None}
        try:
            with self.engine.begin() as conn:
                if conn.execute(sa.select(source_revocations.c.name)
                                .where(source_revocations.c.name == name)).first():
                    raise StoreError("source_revoked")
                taken = conn.execute(sa.select(sources.c.id)
                                     .where(sources.c.name == name)).scalar()
                if taken is not None:
                    raise StoreError("source_name_has_history" if self._deleted_with_history(
                        conn, name, str(taken)) else "source_name_taken")
                conn.execute(folder_sources.insert().values(**row))
                self._source_event(conn, name, kind, "created", None, actor)
                if scan_now:
                    self._source_event(conn, name, kind, "scan_requested", None, actor)
        except sa.exc.IntegrityError:
            raise StoreError("source_name_taken") from None
        return row

    @staticmethod
    def _deleted_with_history(conn: sa.Connection, name: str, source_id: str) -> bool:
        """sap R18 (user decision 2026-12-07, "keep the 409, explain it"): the name belongs to
        a source that was deleted (no saved or folder definition now) after it ran: its runs
        and findings stay under the name, so the name stays taken."""
        if conn.execute(sa.select(folder_sources.c.name)
                        .where(folder_sources.c.name == name)).first():
            return False
        deleted = conn.execute(sa.select(source_events.c.id).where(source_events.c.name == name)
                               .where(source_events.c.action == "deleted").limit(1)).first()
        ran = conn.execute(sa.select(runs.c.id).where(runs.c.source_id == source_id)
                           .limit(1)).first()
        return deleted is not None and ran is not None

    def update_saved_source(self, name: str, *, settings: dict[str, Any],
                            interval_minutes: int | None, actor: str,
                            credentials: bytes | None = None, root: str | None = None,
                            clear_credentials: bool = False,
                            schedule: dict[str, Any] | None = None) -> bool:
        """web W24: new settings and schedule (and a folder source's folder); new credentials
        when given, else the stored ones are kept, unless clear_credentials (web W43b: every
        secret now named on the server, so none stored may be reused elsewhere later). False
        when there is no such source."""
        values: dict[str, Any] = {"settings": settings, "interval_minutes": interval_minutes}
        if root is not None:
            values["root"] = root
        if clear_credentials and credentials is None:
            values.update(credentials=None, credentials_set_by=None, credentials_set_ms=None)
        if credentials is not None:
            values.update(credentials=credentials, credentials_set_by=actor,
                          credentials_set_ms=self.clock())
        with self.engine.begin() as conn:
            found = conn.execute(sa.select(folder_sources.c.kind, folder_sources.c.schedule)
                                 .where(folder_sources.c.name == name)).first()
            if found is None:
                return False
            kind = found.kind
            values["schedule"] = _stamped(found.schedule, schedule, self.clock())  # web W93
            conn.execute(folder_sources.update().where(folder_sources.c.name == name)
                         .values(**values))
            self._source_event(conn, name, kind, "changed", None, actor)
            if credentials is not None:
                self._source_event(conn, name, kind, "credentials_set", None, actor)
        return True

    def replace_saved_credentials(self, name: str, credentials: bytes, *, expected: bytes) -> bool:
        """web W43d: a rotated refresh token kept with a saved source: its credentials replaced
        only if they are still the ones the run started with (an admin's sign-in in between is
        never overwritten). True when replaced."""
        with self.engine.begin() as conn:
            row = conn.execute(sa.select(folder_sources.c.kind, folder_sources.c.credentials)
                               .where(folder_sources.c.name == name)).first()
            if row is None or row.credentials != expected:
                return False
            conn.execute(folder_sources.update().where(folder_sources.c.name == name)
                         .values(credentials=credentials))
            self._source_event(conn, name, row.kind, "credentials_rotated", None, "worker")
        return True

    def latest_started_ms(self, name: str) -> int | None:
        """web W93: when the source's latest full run started (a changes run is not a scan)."""
        with self._read() as conn:
            value = conn.execute(
                sa.select(sa.func.max(runs.c.started_ms))
                .join(sources, runs.c.source_id == sources.c.id)
                .where(sources.c.name == name)
                .where(runs.c.status.notin_(CHANGES_STATUSES))).scalar()
        return int(value) if value is not None else None

    def set_scan_schedule(self, name: str, *, schedule: dict[str, Any] | None,
                          interval_minutes: int | None, actor: str) -> bool:
        """web W93: a saved source's schedule on its own (Schedule on the Sources page): a
        schedule, or the older interval, or neither. False when there is no such source."""
        with self.engine.begin() as conn:
            found = conn.execute(sa.select(folder_sources.c.kind, folder_sources.c.schedule)
                                 .where(folder_sources.c.name == name)).first()
            if found is None:
                return False
            conn.execute(folder_sources.update().where(folder_sources.c.name == name).values(
                schedule=_stamped(found.schedule, schedule, self.clock()),
                interval_minutes=interval_minutes))
            self._source_event(conn, name, found.kind, "schedule_changed", None, actor)
        return True

    def set_data_class(self, name: str, data_class: str, actor: str) -> bool:
        """gap T112: a saved source's data class (DATA_CLASSES). False when there is no such
        source."""
        if data_class not in DATA_CLASSES:
            raise ValueError("unknown data class")
        with self.engine.begin() as conn:
            kind = conn.execute(sa.select(folder_sources.c.kind)
                                .where(folder_sources.c.name == name)).scalar()
            if kind is None:
                return False
            conn.execute(folder_sources.update().where(folder_sources.c.name == name)
                         .values(data_class=data_class))
            self._source_event(conn, name, kind, "data_class_changed", data_class, actor)
        return True

    def source_tiers(self, names: list[str]) -> dict[str, str]:
        """gap T112: the highest risk tier (RISK_ORDER) any object of each named source holds,
        from its earlier reads. A source never read is left out."""
        if not names:
            return {}
        with self._read() as conn:
            rows = conn.execute(sa.select(sources.c.name, assets.c.tier).distinct()
                                .join(assets, assets.c.source_id == sources.c.id)
                                .where(sources.c.name.in_(names))).all()

        def rank(tier: str) -> int:
            return RISK_ORDER.index(tier) if tier in RISK_ORDER else len(RISK_ORDER)

        best: dict[str, str] = {}
        for row in rows:
            name, tier = str(row.name), str(row.tier)
            if name not in best or rank(tier) < rank(best[name]):
                best[name] = tier
        return best

    def cancel_source_request(self, name: str, actor: str) -> bool:
        """web W92: take a saved source out of the queue (its Scan Now or Resume request), before
        a run has started. False when nothing is queued for it."""
        with self.engine.begin() as conn:
            kind = conn.execute(sa.select(folder_sources.c.kind)
                                .where(folder_sources.c.name == name)
                                .where(folder_sources.c.requested_ms.is_not(None))).scalar()
            if kind is None:
                return False
            done = conn.execute(folder_sources.update().where(folder_sources.c.name == name)
                                .where(folder_sources.c.requested_ms.is_not(None))
                                .values(requested_by=None, requested_ms=None,
                                        request_options=None)).rowcount
            if done:
                self._source_event(conn, name, kind, "scan_cancelled", None, actor)
            return bool(done)

    def queued_sources(self) -> list[dict[str, Any]]:
        """web W48: saved sources asked to scan that have not started yet (a run's start clears
        the request), oldest request first. Names, kinds and who asked; nothing else."""
        with self._read() as conn:
            rows = conn.execute(
                sa.select(folder_sources.c.name, folder_sources.c.kind,
                          folder_sources.c.requested_by, folder_sources.c.requested_ms)
                .where(folder_sources.c.requested_ms.is_not(None))
                .order_by(folder_sources.c.requested_ms)).all()
        return [{"source": r.name, "kind": r.kind, "requested_by": r.requested_by,
                 "requested_ms": r.requested_ms} for r in rows]

    def folder_sources(self) -> list[dict[str, Any]]:
        """Folder sources only (gap T59's list)."""
        return [row for row in self.saved_sources() if row["kind"] == "fs"]

    def saved_sources(self) -> list[dict[str, Any]]:
        """Every saved source, without its credentials: only whether they are set, by whom
        and when (web W24: write-only)."""
        with self._read() as conn:
            rows = conn.execute(sa.select(folder_sources).order_by(folder_sources.c.name)).all()
        out = []
        for row in rows:
            item = dict(row._mapping)
            item["credentials_set"] = item.pop("credentials") is not None
            out.append(item)
        return out

    def saved_source(self, name: str) -> dict[str, Any] | None:
        """One saved source with its encrypted credentials, for a test or a run only."""
        with self._read() as conn:
            row = conn.execute(sa.select(folder_sources)
                               .where(folder_sources.c.name == name)).first()
        return dict(row._mapping) if row else None

    def request_folder_scan(self, name: str, actor: str,
                            options: dict[str, Any] | None = None) -> bool:
        """Run Now. False when there is no such saved source. web W113: options are choices for
        this scan only (jobs.ScanOptions as JSON); None, the source's own settings."""
        with self.engine.begin() as conn:
            kind = conn.execute(sa.select(folder_sources.c.kind)
                                .where(folder_sources.c.name == name)).scalar()
            if kind is None:
                return False
            conn.execute(folder_sources.update().where(folder_sources.c.name == name)
                         .values(requested_by=actor, requested_ms=self.clock(),
                                 request_options=options))
            self._source_event(conn, name, kind, "scan_requested", None, actor)
        return True

    # web W23: the canvas's on/off switch for a saved source's schedule
    def set_schedule_on(self, name: str, on: bool, actor: str) -> bool:
        """Switch a saved source's schedule on or off. False when there is no such source.
        Off, it is not run when due; Scan Now still runs it."""
        with self.engine.begin() as conn:
            kind = conn.execute(sa.select(folder_sources.c.kind)
                                .where(folder_sources.c.name == name)).scalar()
            if kind is None:
                return False
            conn.execute(folder_sources.update().where(folder_sources.c.name == name).values(
                schedule_off_by=None if on else actor, schedule_off_ms=None if on else self.clock()))
            self._source_event(conn, name, kind, "schedule_on" if on else "schedule_off", None,
                               actor)
        return True

    # --- web W23: sources a job file defines -------------------------------------------

    def register_job_sources(self, schedules: dict[str, dict[str, Any]]) -> None:
        """The scheduler records the sources of the jobs it runs (source id -> the schedule's
        timing fields), as it starts. A Scan Now already waiting is kept."""
        now = self.clock()
        with self.engine.begin() as conn:
            known: set[str] = set(conn.execute(sa.select(job_sources.c.source_id).where(
                job_sources.c.source_id.in_(list(schedules)))).scalars())
            for source_id, schedule in schedules.items():
                if conn.execute(sa.select(source_revocations.c.name)
                                .where(source_revocations.c.source_id == source_id)).first():
                    continue
                if source_id in known:
                    conn.execute(job_sources.update().where(job_sources.c.source_id == source_id)
                                 .values(schedule=schedule, seen_ms=now))
                else:
                    conn.execute(job_sources.insert().values(source_id=source_id,
                                                             schedule=schedule, seen_ms=now))

    def job_sources_seen(self, source_ids: list[str]) -> dict[str, int]:
        """The scheduler looks again: renews when it was seen, and returns the Scan Now
        requests waiting for its sources (source id -> when asked)."""
        with self.engine.begin() as conn:
            conn.execute(job_sources.update().where(job_sources.c.source_id.in_(source_ids))
                         .values(seen_ms=self.clock()))
            return {row.source_id: int(row.requested_ms) for row in conn.execute(
                sa.select(job_sources.c.source_id, job_sources.c.requested_ms)
                .where(job_sources.c.source_id.in_(source_ids))
                .where(job_sources.c.requested_ms.is_not(None))).all()}

    def take_job_request(self, source_id: str) -> tuple[bool, str | None]:
        """The scheduler starts a requested run: the request is cleared, once. Returns
        whether there was one, and who asked."""
        with self.engine.begin() as conn:
            row = conn.execute(sa.select(job_sources.c.requested_by, job_sources.c.requested_ms)
                               .where(job_sources.c.source_id == source_id)).first()
            if row is None or row.requested_ms is None:
                return False, None
            won = conn.execute(job_sources.update()
                               .where(job_sources.c.source_id == source_id)
                               .where(job_sources.c.requested_ms == row.requested_ms)
                               .values(requested_by=None, requested_ms=None)).rowcount
        return bool(won), row.requested_by if won else None

    def job_file_sources(self) -> dict[str, dict[str, Any]]:
        """Every source a job file defines, by source name."""
        with self._read() as conn:
            rows = conn.execute(sa.select(sources.c.name, sources.c.kind, job_sources)
                                .join(job_sources, job_sources.c.source_id == sources.c.id)
                                .where(~sa.exists().where(
                                    source_revocations.c.name == sources.c.name))).all()
        return {row.name: dict(row._mapping) for row in rows}

    def request_job_scan(self, name: str, actor: str) -> bool:
        """Scan Now for a source a job file defines. False when there is none by that name."""
        with self.engine.begin() as conn:
            row = conn.execute(sa.select(sources.c.id, sources.c.kind)
                               .join(job_sources, job_sources.c.source_id == sources.c.id)
                               .where(sources.c.name == name)
                               .where(~sa.exists().where(
                                   source_revocations.c.name == sources.c.name))).first()
            if row is None:
                return False
            conn.execute(job_sources.update().where(job_sources.c.source_id == row.id)
                         .values(requested_by=actor, requested_ms=self.clock()))
            self._source_event(conn, name, row.kind, "scan_requested", None, actor)
        return True

    def delete_folder_source(self, name: str, actor: str = "system") -> bool:
        """A saved or folder source's definition and its credentials. sap R18 (user decision
        2026-12-07): a delete is not a revocation; it leaves no tombstone. The source's runs and
        findings stay under `sources`, visible as before, so a source that has run keeps its
        name (source_name_has_history on re-creation, user decision 2026-12-07); one that never
        ran frees it.
        Work still going for it stops: an active run is stopped (source_deleted) and fenced,
        and its queued ledger tasks, partitions and run credentials are cancelled."""
        now = self.clock()
        with self.engine.begin() as conn:
            kind = conn.execute(sa.select(folder_sources.c.kind)
                                .where(folder_sources.c.name == name)).scalar()
            if kind is None:
                return False
            source_id = conn.execute(sa.select(sources.c.id).where(sources.c.name == name)
                                     .where(sources.c.kind == kind)).scalar()
            if source_id is not None:
                self._stop_source_work(conn, str(source_id), actor, now, "source_deleted")
            conn.execute(folder_sources.delete().where(folder_sources.c.name == name))
            self._source_event(conn, name, kind, "deleted", None, actor)
        return True

    def _stop_source_work(self, conn: sa.Connection, source_id: str, actor: str, now: int,
                          code: str) -> None:
        """sap R18: a deleted or revoked source's active run stopped with code and its lease
        fenced (a stale writer gets LeaseLost); every run's queued tasks and partitions
        cancelled and run credentials dropped."""
        lease = conn.execute(sa.select(leases).where(
            leases.c.source_id == source_id).with_for_update()).one_or_none()
        if lease is not None and lease.holder_run_id is not None:
            run_id = str(lease.holder_run_id)
            conn.execute(runs.update().where(runs.c.id == run_id)
                         .where(runs.c.status.in_(("running", "paused")))
                         .values(status="stopped", control="stop", control_by=actor,
                                 control_ms=now, finished_ms=now, error_code=code))
            self._cancel_ledger_tasks(conn, run_id, source_id, now, code)
            conn.execute(leases.update().where(leases.c.source_id == source_id)
                         .values(generation=int(lease.generation) + 1,
                                 holder_run_id=None, heartbeat_ms=None))
            # gap T131 (review m1): what the stopped run committed, as an abandoned run's is
            self._keep_summaries(conn, [source_id])
        source_run_ids = sa.select(runs.c.id).where(runs.c.source_id == source_id)
        conn.execute(tasks.update().where(tasks.c.run_id.in_(source_run_ids))
                     .where(tasks.c.status.in_(("ready", "claimed")))
                     .values(status="cancelled", finished_ms=now, claimed_by=None,
                             error_code=code, ref_sealed=None))
        conn.execute(partition_manifests.update()
                     .where(partition_manifests.c.run_id.in_(source_run_ids))
                     .where(partition_manifests.c.status.in_(("ready", "claimed")))
                     .values(status="cancelled", finished_ms=now, claimed_by=None,
                             ref_sealed=b"", checkpoint_sealed=None))
        conn.execute(run_credentials.delete().where(run_credentials.c.run_id.in_(source_run_ids)))

    def revoke_source(self, name: str, actor: str) -> bool:
        """Fence a source from future runs and hide its data from ordinary result views.

        This is a tombstone, not a purge (sap R18, user decision 2026-12-07): historical runs
        and findings stay in storage, hidden, until retention or a manual purge; nothing purges
        them yet. The tombstone is permanent so a restore cannot silently make the source
        readable again. Only a revoke writes one; a delete does not (delete_folder_source).
        """
        now = self.clock()
        with self.engine.begin() as conn:
            if conn.execute(sa.select(source_revocations.c.name)
                            .where(source_revocations.c.name == name)).first():
                return True
            source = conn.execute(sa.select(sources.c.id, sources.c.kind)
                                  .where(sources.c.name == name)).first()
            saved = conn.execute(sa.select(folder_sources.c.kind)
                                 .where(folder_sources.c.name == name)).scalar()
            if (source is None and saved is None) or (source is not None and source.kind == "upload"):
                return False
            kind = str(source.kind if source is not None else saved)
            source_id = str(source.id) if source is not None else None
            conn.execute(source_revocations.insert().values(
                name=name, kind=kind, revoked_ms=now, revoked_by=actor, source_id=source_id))
            if source_id is not None:
                self._stop_source_work(conn, source_id, actor, now, "source_revoked")
                run_ids = sa.select(runs.c.id).where(runs.c.source_id == source_id)
                conn.execute(alert_events.update()
                             .where(alert_events.c.run_id.in_(run_ids))
                             .where(alert_events.c.status.in_(("pending", "claimed")))
                             .values(status="suppressed", payload={}, claim_token=None,
                                     claimed_ms=None, delivered_to=[]))
                conn.execute(job_sources.delete().where(job_sources.c.source_id == source_id))
                # sap R18 (review M3): only the report snapshots that could hold this source go:
                # a summary, inventory or risk report lists each source it holds by name (names
                # are [A-Za-z0-9_.-], written as they are), so one that never names it holds
                # nothing of it and stays. Upload redaction records are independent.
                named = re.compile(rf"(?<![A-Za-z0-9_.-]){re.escape(name)}(?![A-Za-z0-9_.-])")
                held = [row.id for row in conn.execute(
                    sa.select(reports.c.id, reports.c.content)
                    .where(reports.c.kind.in_(("summary", "inventory", "risk")))
                    .where(reports.c.content.contains(name, autoescape=True)))
                    if named.search(row.content)]
                if held:
                    conn.execute(reports.delete().where(reports.c.id.in_(held)))
            # Deleting the encrypted definition drops saved credentials in the same commit.
            conn.execute(folder_sources.delete().where(folder_sources.c.name == name))
            self._source_event(conn, name, kind, "revoked", "results_hidden", actor)
        return True

    def set_source_owner(self, name: str, owner: str, actor: str) -> dict[str, Any]:
        """web W61: set the owner of a scheduled source (one that has run, or a saved or folder
        source that has not yet). Upload sources and unknown names are refused
        (source_not_found); blank or over OWNER_MAX characters is owner_invalid."""
        owner = owner.strip()
        if not owner or len(owner) > OWNER_MAX:
            raise StoreError("owner_invalid")
        values = {"name": name, "owner": owner, "set_by": actor, "set_ms": self.clock()}
        for attempt in (1, 2):  # two first settings at once: the second insert loses, then updates
            try:
                with self.engine.begin() as conn:
                    kind = conn.execute(sa.select(sources.c.kind)
                                        .where(sources.c.name == name)).scalar()
                    if kind is None:
                        kind = conn.execute(sa.select(folder_sources.c.kind)
                                            .where(folder_sources.c.name == name)).scalar()
                    if kind is None or kind == "upload":
                        raise StoreError("source_not_found")
                    changed = conn.execute(source_owners.update()
                                           .where(source_owners.c.name == name)
                                           .values(**values)).rowcount
                    if not changed:
                        conn.execute(source_owners.insert().values(**values))
                    self._source_event(conn, name, kind, "owner_set", None, actor)
                return values
            except sa.exc.IntegrityError:
                if attempt == 2:
                    raise
        raise AssertionError("unreachable")

    # --- web W119: applications and a source's business context ----------------------

    @staticmethod
    def _text(value: str | None, limit: int, code: str) -> str | None:
        value = (value or "").strip()
        if len(value) > limit:
            raise StoreError(code)
        return value or None

    def applications(self) -> list[dict[str, Any]]:
        """web W119: every application, by name."""
        with self._read() as conn:
            rows = conn.execute(sa.select(applications).order_by(applications.c.name)).all()
        return [dict(r._mapping) for r in rows]

    def save_application(self, application_id: str | None, name: str, organization: str | None,
                         department: str | None, owner: str | None, actor: str) -> dict[str, Any]:
        """web W119: create an application (application_id None) or change one. The name is
        required and unique (application_name_taken); unknown ids are application_not_found."""
        clean = self._text(name, OWNER_MAX, "application_invalid")
        if clean is None:
            raise StoreError("application_invalid")
        values = {"name": clean,
                  "organization": self._text(organization, OWNER_MAX, "application_invalid"),
                  "department": self._text(department, OWNER_MAX, "application_invalid"),
                  "owner": self._text(owner, OWNER_MAX, "application_invalid"),
                  "set_by": actor, "set_ms": self.clock()}
        try:
            with self.engine.begin() as conn:
                if application_id is None:
                    application_id = str(uuid.uuid4())
                    conn.execute(applications.insert().values(id=application_id, **values))
                    action = "app_created"
                else:
                    changed = conn.execute(applications.update()
                                           .where(applications.c.id == application_id)
                                           .values(**values)).rowcount
                    if not changed:
                        raise StoreError("application_not_found")
                    action = "app_changed"
                self._source_event(conn, clean[:100], "application", action, None, actor)
        except sa.exc.IntegrityError:
            raise StoreError("application_name_taken") from None
        return {"id": application_id, **values}

    def delete_application(self, application_id: str, actor: str) -> bool:
        """web W119: remove an application; its sources are left with none."""
        with self.engine.begin() as conn:
            name = conn.execute(sa.select(applications.c.name)
                                .where(applications.c.id == application_id)).scalar()
            if name is None:
                return False
            conn.execute(source_context.update()
                         .where(source_context.c.application_id == application_id)
                         .values(application_id=None))
            conn.execute(applications.delete().where(applications.c.id == application_id))
            self._source_event(conn, name[:100], "application", "app_deleted", None, actor)
        return True

    def set_source_context(self, name: str, application_id: str | None, hosting: str | None,
                           residency: str | None, actor: str) -> dict[str, Any]:
        """web W119: a source's application, hosting and residency, all three replaced (None
        clears one). Unknown sources are source_not_found, as for an owner."""
        if hosting is not None and hosting not in HOSTINGS:
            raise StoreError("hosting_invalid")
        values = {"name": name, "application_id": application_id, "hosting": hosting,
                  "residency": self._text(residency, RESIDENCY_MAX, "residency_invalid"),
                  "set_by": actor, "set_ms": self.clock()}
        with self.engine.begin() as conn:
            kind = conn.execute(sa.select(sources.c.kind).where(sources.c.name == name)).scalar()
            if kind is None:
                kind = conn.execute(sa.select(folder_sources.c.kind)
                                    .where(folder_sources.c.name == name)).scalar()
            if kind is None or kind == "upload":
                raise StoreError("source_not_found")
            if application_id is not None and conn.execute(
                    sa.select(applications.c.id).where(applications.c.id == application_id)).scalar() is None:
                raise StoreError("application_not_found")
            changed = conn.execute(source_context.update().where(source_context.c.name == name)
                                   .values(**values)).rowcount
            if not changed:
                conn.execute(source_context.insert().values(**values))
            self._source_event(conn, name, kind, "context_set", None, actor)
        return values

    def source_contexts(self) -> dict[str, dict[str, Any]]:
        """web W119: source name -> {application_id, hosting, residency, set_by, set_ms}."""
        with self._read() as conn:
            rows = conn.execute(sa.select(source_context)).all()
        return {r.name: dict(r._mapping) for r in rows}

    def source_owners(self) -> dict[str, dict[str, Any]]:
        """web W61: source name -> {owner, set_by, set_ms}."""
        with self._read() as conn:
            rows = conn.execute(sa.select(source_owners)).all()
        return {r.name: {"owner": r.owner, "set_by": r.set_by, "set_ms": r.set_ms} for r in rows}

    def record_source_event(self, name: str, kind: str, action: str, outcome: str | None,
                            actor: str) -> None:
        """web W24: an event that changes nothing else (a test, a run's refusal)."""
        with self.engine.begin() as conn:
            self._source_event(conn, name, kind, action, outcome, actor)

    def _source_event(self, conn: sa.Connection, name: str, kind: str, action: str,
                      outcome: str | None, actor: str) -> None:
        conn.execute(source_events.insert().values(name=name, kind=kind, action=action,
                                                   outcome=outcome, actor=actor,
                                                   created_ms=self.clock()))

    def source_events(self, name: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        query = sa.select(source_events).order_by(source_events.c.id.desc()).limit(limit)
        if name is not None:
            query = query.where(source_events.c.name == name)
        with self._read() as conn:
            return [dict(r._mapping) for r in conn.execute(query).all()]

    def claim_folder_scan(self) -> dict[str, Any] | None:
        """The folder source to run now, claimed: one asked for with Run Now (oldest first),
        else one whose interval has passed since its last run or attempt (or since it was
        added, before any). A claim is an update that only one caller can win."""
        now = self.clock()
        with self._read() as conn:
            rows = [dict(r._mapping) for r in conn.execute(sa.select(folder_sources)).all()]
            started: dict[str, int] = dict(conn.execute(
                sa.select(sources.c.name, sa.func.max(runs.c.started_ms))
                .join(runs, runs.c.source_id == sources.c.id)
                .where(sources.c.name.in_([row["name"] for row in rows]))
                .where(runs.c.status.notin_(CHANGES_STATUSES))
                .group_by(sources.c.name)).all()) if rows else {}

        def due_ms(row: dict[str, Any]) -> int | None:
            return scheduled_due_ms(row, started.get(row["name"]))  # web W23, W93

        requested = sorted((row for row in rows if row["requested_ms"] is not None),
                           key=lambda row: (row["requested_ms"], row["name"]))
        due = [row for row in rows if row["requested_ms"] is None
               and (when := due_ms(row)) is not None and when <= now]
        tiers = self.source_tiers([row["name"] for row in due]) if len(due) > 1 else {}
        due.sort(key=lambda row: admission_key(row["data_class"], tiers.get(row["name"]),
                                               due_ms(row) or 0, row["name"]))  # gap T112
        for row in [*requested, *due]:
            with self.engine.begin() as conn:
                won = conn.execute(
                    folder_sources.update().where(folder_sources.c.name == row["name"])
                    .where(folder_sources.c.requested_ms.is_(None) if row["requested_ms"] is None
                           else folder_sources.c.requested_ms == row["requested_ms"])
                    .where(folder_sources.c.last_attempt_ms.is_(None)
                           if row["last_attempt_ms"] is None
                           else folder_sources.c.last_attempt_ms == row["last_attempt_ms"])
                    .values(requested_ms=None, requested_by=None, request_options=None,
                            last_attempt_ms=now)).rowcount
            if won:  # web W113: a due run never carries a request's choices
                return {**row, "last_attempt_ms": now,
                        "request_options": row["request_options"] if row["requested_ms"] else None}
        return None

    def new_findings(self, run_id: str) -> list[Any]:
        """Findings first seen in a run and not suppressed, counted per asset,
        entity and label: what a new_findings alert reports when it is sent."""
        with self._read() as conn:
            return list(conn.execute(
                sa.select(assets.c.id.label("asset_id"), assets.c.locator,
                          findings.c.entity, findings.c.internal_label,
                          sa.func.count().label("count"))
                .join(assets, findings.c.asset_id == assets.c.id)
                .join(sources, sources.c.id == assets.c.source_id)
                .where(findings.c.first_seen_run_id == run_id)
                .where(~sa.exists().where(source_revocations.c.name == sources.c.name))
                .where(~sa.exists().where(suppressions.c.finding_id == findings.c.id))
                .group_by(assets.c.id, assets.c.locator, findings.c.entity,
                          findings.c.internal_label)
                .order_by(assets.c.locator, findings.c.entity, findings.c.internal_label)
            ).all())

    def findings_by_digest(self, entity: str, normalization_version: str,
                           digests: dict[str, str]) -> list[Any]:
        """Findings of scheduled sources whose value has one of these digests
        (key id -> digest), for the data-subject lookup. Each row also carries
        its asset's columns for diff.finding_status (id is the asset's)."""
        with self._read() as conn:
            return list(conn.execute(
                sa.select(
                    assets.c.id, assets.c.coverage, assets.c.last_scanned_run_id,
                    assets.c.locator, assets.c.source_id, sources.c.name.label("source"),
                    findings.c.id.label("finding_id"), findings.c.structural_path,
                    findings.c.last_seen_run_id, suppressions.c.actor.label("suppressed_by"))
                .join(assets, findings.c.asset_id == assets.c.id)
                .join(sources, assets.c.source_id == sources.c.id)
                .outerjoin(suppressions, suppressions.c.finding_id == findings.c.id)
                .where(sources.c.kind != "upload")
                .where(~sa.exists().where(source_revocations.c.name == sources.c.name))
                .where(findings.c.entity == entity)
                .where(findings.c.normalization_version == normalization_version)
                .where(sa.or_(*[
                    (findings.c.key_id == key_id) & (findings.c.value_digest == digest)
                    for key_id, digest in digests.items()]))
                .order_by(sources.c.name, assets.c.locator, findings.c.structural_path,
                          findings.c.id)
            ).all())

    def sources_awaiting_rescan(self, entity: str, normalization_version: str) -> list[str]:
        """Scheduled sources holding current findings of this entity fingerprinted
        under another normalization version: a lookup cannot compare them until
        the source's next run rescans them (the version is in scan_config_hash)."""
        with self._read() as conn:
            return list(conn.execute(
                sa.select(sources.c.name).distinct()
                .join(assets, assets.c.source_id == sources.c.id)
                .join(findings, findings.c.asset_id == assets.c.id)
                .where(sources.c.kind != "upload")
                .where(~sa.exists().where(source_revocations.c.name == sources.c.name))
                .where(findings.c.entity == entity)
                .where(findings.c.normalization_version != normalization_version)
                .where(findings.c.last_seen_run_id == assets.c.last_scanned_run_id)
                .order_by(sources.c.name)
            ).scalars())

    def upload_matches(self, entity: str, normalization_version: str,
                       digests: dict[str, str]) -> list[Any]:
        """TODOS.md (redesign R6): upload files whose current results hold a value with one of
        these digests, in upload scans still holding their files. Deleting the files removes
        their occurrences, so a deleted upload is never matched. One row per file, with how
        many places in it (occurrences); names are the masked display names."""
        with self._read() as conn:
            return list(conn.execute(
                sa.select(scans.c.id.label("scan_id"), scans.c.name.label("scan"),
                          scan_files.c.id.label("file_id"), scan_files.c.display_name.label("file"),
                          sa.func.count(occurrences.c.id).label("places"))
                .select_from(occurrences)
                .join(scan_files, (occurrences.c.scan_file_id == scan_files.c.id)
                      & (occurrences.c.run_id == scan_files.c.run_id))
                .join(scans, scan_files.c.scan_id == scans.c.id)
                .join(findings, occurrences.c.finding_id == findings.c.id)
                .where(scans.c.files_state == "present")
                .where(findings.c.entity == entity)
                .where(findings.c.normalization_version == normalization_version)
                .where(sa.or_(*[
                    (findings.c.key_id == key_id) & (findings.c.value_digest == digest)
                    for key_id, digest in digests.items()]))
                .group_by(scans.c.id, scans.c.name, scans.c.created_ms, scan_files.c.id,
                          scan_files.c.display_name, scan_files.c.ordinal)
                .order_by(scans.c.created_ms.desc(), scans.c.id, scan_files.c.ordinal)
            ).all())

    def assets_entities(self, asset_ids: list[str]) -> dict[str, set[str]]:
        """web W112: the data types each asset's latest read found, not suppressed. Types only."""
        out: dict[str, set[str]] = {a: set() for a in asset_ids}
        if not asset_ids:
            return out
        with self._read() as conn:
            for asset_id, entity in conn.execute(
                    sa.select(assets.c.id, findings.c.entity).distinct()
                    .join(assets, findings.c.asset_id == assets.c.id)
                    .where(assets.c.id.in_(asset_ids))
                    .where(findings.c.last_seen_run_id == assets.c.last_scanned_run_id)
                    .where(~sa.exists().where(suppressions.c.finding_id == findings.c.id))).all():
                out[str(asset_id)].add(str(entity))
        return out

    def file_entities(self, file_ids: list[str]) -> dict[str, set[str]]:
        """web W112: the data types an upload file's current results hold. Types only."""
        out: dict[str, set[str]] = {f: set() for f in file_ids}
        if not file_ids:
            return out
        with self._read() as conn:
            for file_id, entity in conn.execute(
                    sa.select(scan_files.c.id, findings.c.entity).distinct()
                    .select_from(occurrences)
                    .join(scan_files, (occurrences.c.scan_file_id == scan_files.c.id)
                          & (occurrences.c.run_id == scan_files.c.run_id))
                    .join(findings, occurrences.c.finding_id == findings.c.id)
                    .where(scan_files.c.id.in_(file_ids))).all():
                out[str(file_id)].add(str(entity))
        return out

    def uploads_awaiting_rescan(self, entity: str, normalization_version: str) -> list[Any]:
        """Upload scans still holding files whose current findings of this entity were
        fingerprinted under other normalization rules: they cannot be compared until scanned
        again (uploads are not rescanned on their own)."""
        with self._read() as conn:
            return list(conn.execute(
                sa.select(scans.c.id.label("scan_id"), scans.c.name.label("scan")).distinct()
                .select_from(occurrences)
                .join(scan_files, (occurrences.c.scan_file_id == scan_files.c.id)
                      & (occurrences.c.run_id == scan_files.c.run_id))
                .join(scans, scan_files.c.scan_id == scans.c.id)
                .join(findings, occurrences.c.finding_id == findings.c.id)
                .where(scans.c.files_state == "present")
                .where(findings.c.entity == entity)
                .where(findings.c.normalization_version != normalization_version)
                .order_by(scans.c.name, scans.c.id)
            ).all())

    # --- custom data types ---------------------------------------------------------

    MAX_CUSTOM_TYPES = 100

    def create_custom_type(self, entity: str, name: str, description: str,
                           definition: dict[str, Any], actor: str) -> dict[str, Any]:
        values = dict(id=str(uuid.uuid4()), entity=entity, name=name, description=description,
                      definition=definition, created_by=actor, created_ms=self.clock(),
                      updated_by=None, updated_ms=None)
        try:
            with self.engine.begin() as conn:
                count = conn.execute(sa.select(sa.func.count()).select_from(custom_types)
                                     ).scalar_one()
                if count >= self.MAX_CUSTOM_TYPES:
                    raise StoreError("custom_type_limit")
                conn.execute(custom_types.insert().values(**values))
        except sa.exc.IntegrityError:  # the unique entity
            raise StoreError("custom_type_exists") from None
        return values

    def list_custom_types(self) -> list[dict[str, Any]]:
        with self._read() as conn:
            rows = conn.execute(sa.select(custom_types).order_by(custom_types.c.name)).all()
        return [dict(row._mapping) for row in rows]

    def update_custom_type(self, custom_type_id: str, description: str,
                           definition: dict[str, Any], actor: str) -> dict[str, Any]:
        """web W50: a custom type's pattern, label, check and description, changed in place.
        Its name and entity stay: scans, policies and decisions know it by them."""
        with self.engine.begin() as conn:
            changed = conn.execute(
                custom_types.update().where(custom_types.c.id == custom_type_id)
                .values(description=description, definition=definition, updated_by=actor,
                        updated_ms=self.clock())).rowcount
            row = conn.execute(sa.select(custom_types)
                               .where(custom_types.c.id == custom_type_id)).first()
        if not changed or row is None:
            raise StoreError("custom_type_not_found")
        return dict(row._mapping)

    def custom_type(self, custom_type_id: str) -> dict[str, Any] | None:
        with self._read() as conn:
            row = conn.execute(sa.select(custom_types)
                               .where(custom_types.c.id == custom_type_id)).first()
        return dict(row._mapping) if row is not None else None

    def delete_custom_type(self, custom_type_id: str) -> None:
        with self.engine.begin() as conn:
            removed = conn.execute(custom_types.delete()
                                   .where(custom_types.c.id == custom_type_id)).rowcount
        if not removed:
            raise StoreError("custom_type_not_found")

    # --- saved policies ------------------------------------------------------------

    def create_policy(self, name: str, config: dict[str, Any], actor: str) -> dict[str, Any]:
        values = dict(id=str(uuid.uuid4()), name=name, config=config, created_by=actor,
                      created_ms=self.clock(), updated_by=None, updated_ms=None)
        try:
            with self.engine.begin() as conn:
                conn.execute(policies.insert().values(**values))
        except sa.exc.IntegrityError:  # the unique name
            raise StoreError("policy_name_taken") from None
        return values

    def list_policies(self) -> list[dict[str, Any]]:
        with self._read() as conn:
            rows = conn.execute(sa.select(policies).order_by(policies.c.name)).all()
        return [dict(row._mapping) for row in rows]

    def update_policy(self, policy_id: str, name: str, config: dict[str, Any],
                      actor: str) -> dict[str, Any]:
        """web W50: a saved policy's name and settings, replaced in place. Scans that started
        from it keep their own configuration."""
        try:
            with self.engine.begin() as conn:
                changed = conn.execute(
                    policies.update().where(policies.c.id == policy_id)
                    .values(name=name, config=config, updated_by=actor,
                            updated_ms=self.clock())).rowcount
                row = conn.execute(sa.select(policies).where(policies.c.id == policy_id)).first()
        except sa.exc.IntegrityError:  # the unique name
            raise StoreError("policy_name_taken") from None
        if not changed or row is None:
            raise StoreError("policy_not_found")
        return dict(row._mapping)

    def delete_policy(self, policy_id: str) -> None:
        with self.engine.begin() as conn:
            removed = conn.execute(policies.delete().where(policies.c.id == policy_id)).rowcount
        if not removed:
            raise StoreError("policy_not_found")

    # --- browser sessions ----------------------------------------------------------

    def create_session(self, token_hash: str, actor: str, csrf: str, ttl_ms: int,
                       key_digest: str | None = None) -> int:
        """Store a new session and drop expired ones. Returns when it expires."""
        now = self.clock()
        with self.engine.begin() as conn:
            conn.execute(sessions.delete().where(sessions.c.expires_ms <= now))
            conn.execute(sessions.insert().values(
                token_hash=token_hash, actor=actor, csrf=csrf, created_ms=now,
                expires_ms=now + ttl_ms, key_digest=key_digest))
        return now + ttl_ms

    def session(self, token_hash: str) -> Any:
        """The session, or None when there is none or it has expired."""
        with self._read() as conn:
            return conn.execute(
                sa.select(sessions).where(sessions.c.token_hash == token_hash)
                .where(sessions.c.expires_ms > self.clock())
            ).first()

    def delete_session(self, token_hash: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(sessions.delete().where(sessions.c.token_hash == token_hash))

    def record_lookup(self, actor: str, entity: str, matches: int) -> None:
        with self.engine.begin() as conn:
            conn.execute(lookup_events.insert().values(
                actor=actor, entity=entity, matches=matches, created_ms=self.clock()))

    def lookup_history(self, limit: int) -> list[Any]:
        """Lookups, newest first."""
        with self._read() as conn:
            return list(conn.execute(
                sa.select(lookup_events).order_by(lookup_events.c.id.desc()).limit(limit)
            ).all())

    def _suppressible(self, conn: sa.Connection, finding_id: str) -> None:
        """Only findings of scheduled sources: upload scans are reviewed through
        their own decisions."""
        found = conn.execute(
            sa.select(findings.c.id)
            .join(assets, findings.c.asset_id == assets.c.id)
            .join(sources, assets.c.source_id == sources.c.id)
            .where(findings.c.id == finding_id).where(sources.c.kind != "upload")
        ).first()
        if found is None:
            raise StoreError("finding_not_found")

    def suppress_finding(self, finding_id: str, reason: str, actor: str) -> dict[str, Any]:
        """Mark a finding a false positive. Repeating it changes nothing: the
        first reviewer, reason and time stay.

        Insert first: the key decides. A check-then-insert let two reviewers
        submitting at once both pass the check, and the second got a 500."""
        values = dict(finding_id=finding_id, reason=reason, actor=actor, created_ms=self.clock())
        try:
            with self.engine.begin() as conn:
                self._suppressible(conn, finding_id)
                conn.execute(suppressions.insert().values(**values))
                conn.execute(suppression_events.insert().values(action="suppress", **values))
                self._keep_summaries_of_findings(conn, [finding_id])  # gap T131
                return values
        except sa.exc.IntegrityError:  # already suppressed (the finding exists: checked above)
            with self._read() as conn:
                row = conn.execute(  # the same keys as a first mark (web W121's link left out)
                    sa.select(*(suppressions.c[key] for key in values))
                    .where(suppressions.c.finding_id == finding_id)
                ).first()
            if row is None:  # lifted again in between, or another constraint: never hidden
                raise
            return dict(row._mapping)

    def lift_suppression(self, finding_id: str, actor: str) -> None:
        with self.engine.begin() as conn:
            removed = conn.execute(
                suppressions.delete().where(suppressions.c.finding_id == finding_id)
            ).rowcount
            if not removed:
                raise StoreError("suppression_not_found")
            conn.execute(suppression_events.insert().values(
                finding_id=finding_id, action="lift", reason=None, actor=actor,
                created_ms=self.clock()))
            self._keep_summaries_of_findings(conn, [finding_id])  # gap T131

    # --- web W121: element reviews ------------------------------------------------

    def element_finding_counts(self, source_id: str, asset_ids: list[str]) -> list[dict[str, Any]]:
        """One object's standing findings (as inventory_finding_counts decides) counted per
        structural path, data type, validation code, current and marked not sensitive. Codes and
        counts only; never a value."""
        current = (findings.c.last_seen_run_id == assets.c.last_scanned_run_id)
        suppressed = sa.exists().where(suppressions.c.finding_id == findings.c.id)
        current_flag = sa.case((current, 1), else_=0).label("current")
        suppressed_flag = sa.case((suppressed, 1), else_=0).label("suppressed")
        keys: list[Any] = [findings.c.structural_path, findings.c.entity, findings.c.validation,
                           current_flag, suppressed_flag]
        query = (sa.select(*keys, sa.func.count().label("count"))
                 .join(assets, findings.c.asset_id == assets.c.id)
                 .where(assets.c.source_id == source_id)
                 .where(assets.c.id.in_(asset_ids))
                 .where(self._listed_now())
                 .where(sa.or_(current, assets.c.coverage.notin_(COMPLETE_COVERAGES)))
                 .group_by(*keys))
        with self._read() as conn:
            rows = [dict(r._mapping) for r in conn.execute(query).all()]
        return [{**row, "current": bool(row["current"]), "suppressed": bool(row["suppressed"]),
                 "count": int(row["count"])} for row in rows]

    def element_reviews_of(self, source_id: str, object_key: str) -> list[dict[str, Any]]:
        with self._read() as conn:
            return [dict(r._mapping) for r in conn.execute(
                sa.select(element_reviews).where(element_reviews.c.source_id == source_id)
                .where(element_reviews.c.object_key == object_key)).all()]

    def review_element(self, *, name: str, kind: str, source_id: str, object_key: str,
                       asset_ids: list[str], path: str, entity: str, decision: str,
                       reason: str | None, actor: str) -> dict[str, Any] | None:
        """web W121: set (confirmed, rejected) or clear (none) a reviewer's decision on one
        element. A rejection marks every finding of the element in the object not sensitive
        (those not marked already), linked to the review; replacing or clearing a decision lifts
        only those marks. Each decision is kept in element_review_events and is a source event."""
        if decision not in ELEMENT_DECISIONS:
            raise StoreError("element_decision_invalid")
        now = self.clock()
        where = sa.and_(element_reviews.c.source_id == source_id,
                        element_reviews.c.object_key == object_key,
                        element_reviews.c.structural_path == path,
                        element_reviews.c.entity == entity)
        try:
            with self.engine.begin() as conn:
                existing = conn.execute(sa.select(element_reviews.c.id).where(where)).first()
                if existing is None and decision == "none":
                    return None
                if existing is not None:
                    self._lift_element_marks(conn, str(existing.id), actor, now)
                    conn.execute(element_reviews.delete().where(element_reviews.c.id == existing.id))
                row: dict[str, Any] | None = None
                if decision != "none":
                    review_id = str(uuid.uuid4())
                    row = dict(id=review_id, source_id=source_id, object_key=object_key,
                               structural_path=path, entity=entity, decision=decision,
                               reason=reason, actor=actor, created_ms=now)
                    conn.execute(element_reviews.insert().values(**row))
                    if decision == "rejected":
                        self._mark_element(conn, review_id, asset_ids, path, entity,
                                           reason or "", actor, now)
                conn.execute(element_review_events.insert().values(
                    source_id=source_id, object_key=object_key, structural_path=path,
                    entity=entity, decision=decision, reason=reason, actor=actor, created_ms=now))
                self._source_event(conn, name, kind, "element_reviewed", decision, actor)
                self._keep_summaries(conn, [source_id])  # gap T131: its marks change the figures
                return row
        except sa.exc.IntegrityError:  # another reviewer's decision landed first
            raise StoreError("element_review_conflict") from None

    def _mark_element(self, conn: Any, review_id: str, asset_ids: list[str], path: str,
                      entity: str, reason: str, actor: str, now: int) -> None:
        marked = sa.exists().where(suppressions.c.finding_id == findings.c.id)
        ids = [str(r[0]) for r in conn.execute(
            sa.select(findings.c.id).where(findings.c.asset_id.in_(asset_ids))
            .where(findings.c.structural_path == path).where(findings.c.entity == entity)
            .where(~marked)).all()]
        for finding_id in ids:
            values = dict(finding_id=finding_id, reason=reason, actor=actor, created_ms=now)
            conn.execute(suppressions.insert().values(element_review_id=review_id, **values))
            conn.execute(suppression_events.insert().values(action="suppress", **values))

    def _lift_element_marks(self, conn: Any, review_id: str, actor: str, now: int) -> None:
        ids = [str(r[0]) for r in conn.execute(
            sa.select(suppressions.c.finding_id)
            .where(suppressions.c.element_review_id == review_id)).all()]
        if ids:
            conn.execute(suppressions.delete().where(suppressions.c.finding_id.in_(ids)))
        for finding_id in ids:
            conn.execute(suppression_events.insert().values(
                finding_id=finding_id, action="lift", reason=None, actor=actor, created_ms=now))

    def suppressions_for_source(self, source_id: str) -> list[Any]:
        with self._read() as conn:
            return list(conn.execute(
                sa.select(suppressions, findings.c.entity, findings.c.structural_path,
                          findings.c.key_id, assets.c.locator)
                .join(findings, suppressions.c.finding_id == findings.c.id)
                .join(assets, findings.c.asset_id == assets.c.id)
                .where(assets.c.source_id == source_id)
                .order_by(assets.c.locator, findings.c.structural_path, findings.c.entity,
                          suppressions.c.finding_id)
            ).all())

    def suppression_history(self, finding_id: str) -> list[Any]:
        with self._read() as conn:
            return list(conn.execute(
                sa.select(suppression_events)
                .where(suppression_events.c.finding_id == finding_id)
                .order_by(suppression_events.c.id)
            ).all())

    # --- alert outbox ------------------------------------------------------------

    def _enqueue(self, conn: sa.Connection, run_id: str, kind: str, payload: dict[str, Any]) -> str:
        event_id = str(uuid.uuid4())
        conn.execute(alert_events.insert().values(
            id=event_id, run_id=run_id, kind=kind, payload=payload, status="pending",
            attempts=0, created_ms=self.clock(),
        ))
        return event_id

    def enqueue_event(self, lease: Lease, kind: str, payload: dict[str, Any]) -> str:
        with self.engine.begin() as conn:
            self._fence(conn, lease)
            return self._enqueue(conn, lease.run_id, kind, payload)

    def claim_events(self, claim_ttl_ms: int, limit: int = 50,
                     source_id: str | None = None) -> list[ClaimedEvent]:
        """Claim pending events, and claimed events whose claim expired (the
        claimer crashed). Each claim gets a fresh token. With source_id, only
        that source's events (each job delivers through its own sinks)."""
        now = self.clock()
        claimable = (alert_events.c.status == "pending") | (
            (alert_events.c.status == "claimed")
            & (alert_events.c.claimed_ms < now - claim_ttl_ms)
        )
        if source_id is not None:
            claimable = claimable & alert_events.c.run_id.in_(
                sa.select(runs.c.id).where(runs.c.source_id == source_id)
            )
        claimed: list[ClaimedEvent] = []
        with self.engine.begin() as conn:
            query = (
                sa.select(alert_events).where(claimable)
                .order_by(alert_events.c.created_ms).limit(limit)
            )
            if self.engine.dialect.name == "postgresql":
                query = query.with_for_update(skip_locked=True)
            for row in conn.execute(query).all():
                token = str(uuid.uuid4())
                updated = conn.execute(
                    alert_events.update()
                    .where(alert_events.c.id == row.id)
                    .where(alert_events.c.status == row.status)
                    .where(sa.func.coalesce(alert_events.c.claim_token, "")
                           == (row.claim_token or ""))
                    .values(status="claimed", claim_token=token, claimed_ms=now)
                ).rowcount
                if updated == 1:
                    claimed.append(ClaimedEvent(row.id, token, row.kind, row.payload,
                                                row.attempts, tuple(row.delivered_to or ())))
        return claimed

    def ack_event(self, event: ClaimedEvent, status: str = "sent") -> bool:
        """Mark sent, or "suppressed" when every finding it reported was
        suppressed before delivery. Returns False if the claim expired and was
        taken over."""
        with self.engine.begin() as conn:
            return conn.execute(
                alert_events.update()
                .where(alert_events.c.id == event.id)
                .where(alert_events.c.claim_token == event.token)
                .values(status=status, sent_ms=self.clock(), claim_token=None)
            ).rowcount == 1

    def record_delivery(self, event: ClaimedEvent, key: str) -> bool:
        """Note that one destination accepted the event, so a retry skips it.
        Returns False if the claim expired and was taken over."""
        with self.engine.begin() as conn:
            row = conn.execute(
                sa.select(alert_events.c.delivered_to)
                .where(alert_events.c.id == event.id)
                .where(alert_events.c.claim_token == event.token)
            ).first()
            if row is None:
                return False
            delivered = list(row.delivered_to or [])
            if key not in delivered:
                delivered.append(key)
            return conn.execute(
                alert_events.update()
                .where(alert_events.c.id == event.id)
                .where(alert_events.c.claim_token == event.token)
                .values(delivered_to=delivered)
            ).rowcount == 1

    def release_event(self, event: ClaimedEvent) -> bool:
        """Return a failed delivery to pending with its attempt count raised."""
        with self.engine.begin() as conn:
            return conn.execute(
                alert_events.update()
                .where(alert_events.c.id == event.id)
                .where(alert_events.c.claim_token == event.token)
                .values(status="pending", claim_token=None, claimed_ms=None,
                        attempts=event.attempts + 1)
            ).rowcount == 1

    def event_counts(self) -> dict[str, int]:
        with self._read() as conn:
            rows: Any = conn.execute(
                sa.select(alert_events.c.status, sa.func.count())
                .group_by(alert_events.c.status)
            ).all()
        return {str(status): int(count) for status, count in rows}

    # --- upload scans ------------------------------------------------------------
    #
    # Scan state (scans.state), driven by the API (requests) and the worker:
    #
    #   draft --queue--> queued --claim--> running
    #   running --pause--> pausing --worker checkpoint--> paused --resume--> queued
    #   running/pausing --stop--> stopping --worker checkpoint--> stopped
    #   paused/queued --stop--> stopped
    # The worker finishes the file in hand before a checkpoint (web K2, K3; PRD S2, S4).
    #   running --all files done--> completed;  worker error --> failed
    #
    # The worker holds the scan source's lease while running, so every write it
    # makes is fenced exactly like a scheduled run's.

    def create_draft_scan(self, name: str, created_by: str, retention_days: int) -> str:
        scan_id = str(uuid.uuid4())
        source_id = self.ensure_source(f"upload:{scan_id}", "upload")
        now = self.clock()
        with self.engine.begin() as conn:
            conn.execute(scans.insert().values(
                id=scan_id, source_id=source_id, name=name, state="draft", control=None,
                config={}, config_hash="", created_by=created_by, created_ms=now,
                files_total=0, files_state="present",
                expires_ms=now + retention_days * 86_400_000,
            ))
        return scan_id

    def _upload_bytes(self, conn: sa.Connection, scan_id: str, now: int,
                      except_reservation: str | None = None) -> int:
        """Bytes a draft scan holds: its stored files and its live uploads (web W7)."""
        stored = conn.execute(
            sa.select(sa.func.coalesce(sa.func.sum(scan_files.c.size_bytes), 0))
            .where(scan_files.c.scan_id == scan_id)).scalar() or 0
        live = sa.select(sa.func.coalesce(sa.func.sum(upload_reservations.c.size_bytes), 0)) \
            .where(upload_reservations.c.scan_id == scan_id) \
            .where(upload_reservations.c.touched_ms > now - UPLOAD_RESERVATION_TTL_MS)
        if except_reservation is not None:
            live = live.where(upload_reservations.c.id != except_reservation)
        return int(stored) + int(conn.execute(live).scalar() or 0)

    def _check_room(self, conn: sa.Connection, scan_id: str, now: int, size_bytes: int,
                    except_reservation: str | None = None) -> None:
        """One more file of this size fits the upload: UPLOAD_MAX_BYTES and (web W20, PRD
        U5) UPLOAD_MAX_FILES, counting the files stored and the uploads still sending."""
        if self._upload_bytes(conn, scan_id, now, except_reservation) + size_bytes > UPLOAD_MAX_BYTES:
            raise StoreError("upload_size_limit")
        stored = conn.execute(sa.select(scans.c.files_total)
                              .where(scans.c.id == scan_id)).scalar() or 0
        sending = sa.select(sa.func.count()).select_from(upload_reservations) \
            .where(upload_reservations.c.scan_id == scan_id) \
            .where(upload_reservations.c.touched_ms > now - UPLOAD_RESERVATION_TTL_MS)
        if except_reservation is not None:
            sending = sending.where(upload_reservations.c.id != except_reservation)
        if int(stored) + int(conn.execute(sending).scalar() or 0) + 1 > UPLOAD_MAX_FILES:
            raise StoreError("upload_file_count_limit")

    # web W7: an upload in progress holds its room, and keeps the scan from starting
    def reserve_upload(self, scan_id: str, size_bytes: int,
                       session: "UploadSession | None" = None) -> str:
        """Hold room for one file about to stream into a draft scan. Refused when the scan
        is not a draft, or when the file would take the upload over UPLOAD_MAX_BYTES or
        UPLOAD_MAX_FILES with the files stored and the uploads still running. With a
        session (web W20), the file arrives in pieces and can be resumed."""
        reservation_id, now = str(uuid.uuid4()), self.clock()
        with self.engine.begin() as conn:
            scan = conn.execute(sa.select(scans.c.state, scans.c.files_state)
                                .where(scans.c.id == scan_id).with_for_update()).first()
            if scan is None:
                raise StoreError("scan_not_found")
            if scan.state != "draft" or scan.files_state != "present":
                raise StoreError("scan_not_draft")
            conn.execute(upload_reservations.delete().where(sa.or_(
                sa.and_(upload_reservations.c.storage_key.is_(None),
                        upload_reservations.c.touched_ms <= now - UPLOAD_RESERVATION_TTL_MS),
                upload_reservations.c.touched_ms <= now - UPLOAD_SESSION_TTL_MS)))
            self._check_room(conn, scan_id, now, size_bytes)
            conn.execute(upload_reservations.insert().values(
                id=reservation_id, scan_id=scan_id, size_bytes=size_bytes, touched_ms=now,
                **(session._asdict() if session else {})))
        return reservation_id

    def upload_session(self, reservation_id: str, scan_id: str) -> dict[str, Any] | None:
        """A file of this scan being sent in pieces (web W20), while it can be resumed."""
        with self._read() as conn:
            row = conn.execute(sa.select(upload_reservations).where(
                upload_reservations.c.id == reservation_id,
                upload_reservations.c.scan_id == scan_id,
                upload_reservations.c.storage_key.is_not(None),
                upload_reservations.c.touched_ms > self.clock() - UPLOAD_SESSION_TTL_MS)).first()
        return dict(row._mapping) if row else None

    def resume_upload(self, reservation_id: str, scan_id: str) -> dict[str, Any]:
        """Another piece of a file sent in pieces is arriving (web W20): renew it. Refused
        when it is gone or past UPLOAD_SESSION_TTL_MS (upload_not_found) or the scan is no
        longer a draft. One that went quiet gave up its room, so the room is checked again."""
        now = self.clock()
        with self.engine.begin() as conn:
            scan = conn.execute(sa.select(scans.c.state, scans.c.files_state)
                                .where(scans.c.id == scan_id).with_for_update()).first()
            row = conn.execute(sa.select(upload_reservations).where(
                upload_reservations.c.id == reservation_id,
                upload_reservations.c.scan_id == scan_id,
                upload_reservations.c.storage_key.is_not(None),
                upload_reservations.c.touched_ms > now - UPLOAD_SESSION_TTL_MS)).first()
            if scan is None or row is None:
                raise StoreError("upload_not_found")
            if scan.state != "draft" or scan.files_state != "present":
                raise StoreError("scan_not_draft")
            if row.touched_ms <= now - UPLOAD_RESERVATION_TTL_MS:
                self._check_room(conn, scan_id, now, row.size_bytes, reservation_id)
            conn.execute(upload_reservations.update()
                         .where(upload_reservations.c.id == reservation_id)
                         .values(touched_ms=now))
        return {**row._mapping, "touched_ms": now}

    def touch_upload(self, reservation_id: str) -> None:
        """The upload is still sending (web W7)."""
        with self.engine.begin() as conn:
            conn.execute(upload_reservations.update()
                         .where(upload_reservations.c.id == reservation_id)
                         .values(touched_ms=self.clock()))

    def release_upload(self, reservation_id: str) -> None:
        """The upload ended without a stored file (web W7)."""
        with self.engine.begin() as conn:
            conn.execute(upload_reservations.delete()
                         .where(upload_reservations.c.id == reservation_id))

    def add_scan_file(self, scan_id: str, upload: "UploadedFile",
                      reservation_id: str | None = None) -> str:
        """Attach one stored upload to a draft scan, ending its reservation (web W7) in
        the same transaction. display_name must already be masked by the caller; it is
        shown in the UI, never logged."""
        file_id = str(uuid.uuid4())
        with self.engine.begin() as conn:
            scan = conn.execute(sa.select(scans.c.state, scans.c.files_total,
                                          scans.c.files_state)
                                .where(scans.c.id == scan_id)).first()
            if scan is None:
                raise StoreError("scan_not_found")
            if scan.state != "draft" or scan.files_state != "present":
                raise StoreError("scan_not_draft")
            if reservation_id is not None:
                conn.execute(upload_reservations.delete()
                             .where(upload_reservations.c.id == reservation_id))
            self._check_room(conn, scan_id, self.clock(), upload.size_bytes, reservation_id)
            # Next position after the highest so far: files can be removed from a
            # draft, so the count is not a free position.
            last = conn.execute(sa.select(sa.func.max(scan_files.c.ordinal))
                                .where(scan_files.c.scan_id == scan_id)).scalar()
            conn.execute(scan_files.insert().values(
                id=file_id, scan_id=scan_id, asset_id=None, run_id=None,
                display_name=upload.display_name, ordinal=0 if last is None else last + 1,
                extension=upload.extension, size_bytes=upload.size_bytes,
                content_sha256=upload.content_sha256, storage_key=upload.storage_key,
                stage="queued", coverage=None, coverage_reasons=[], error_code=None,
                findings_count=0,
            ))
            conn.execute(scans.update().where(scans.c.id == scan_id)
                         .values(files_total=scan.files_total + 1))
        return file_id

    # PRD U9: the person names the upload
    def rename_scan(self, scan_id: str, name: str) -> None:
        with self.engine.begin() as conn:
            if conn.execute(scans.update().where(scans.c.id == scan_id)
                            .values(name=name)).rowcount != 1:
                raise StoreError("scan_not_found")

    def remove_draft_file(self, scan_id: str, scan_file_id: str) -> str:
        """Take one file out of a draft scan (Upload's Remove). Returns its storage
        key so the caller deletes the encrypted object."""
        with self.engine.begin() as conn:
            scan = conn.execute(sa.select(scans.c.state, scans.c.files_state)
                                .where(scans.c.id == scan_id).with_for_update()).first()
            if scan is None:
                raise StoreError("scan_not_found")
            if scan.state != "draft" or scan.files_state != "present":
                raise StoreError("scan_not_draft")
            key = conn.execute(sa.select(scan_files.c.storage_key)
                               .where(scan_files.c.id == scan_file_id)
                               .where(scan_files.c.scan_id == scan_id)).scalar_one_or_none()
            if key is None:
                raise StoreError("file_not_found")
            conn.execute(scan_files.delete().where(scan_files.c.id == scan_file_id))
            conn.execute(scans.update().where(scans.c.id == scan_id)
                         .values(files_total=scans.c.files_total - 1))
        return key

    # PRD C9: the configuration is stored and fixed at start
    def queue_scan(self, scan_id: str, config: dict[str, Any], config_hash: str,
                   actor: str | None = None) -> None:
        with self.engine.begin() as conn:
            # Locked as reserve_upload locks it (web W7): an upload cannot slip in between
            # the check for live uploads below and the start.
            scan = conn.execute(sa.select(scans.c.state, scans.c.files_total,
                                          scans.c.files_state)
                                .where(scans.c.id == scan_id).with_for_update()).first()
            if scan is None:
                raise StoreError("scan_not_found")
            if scan.state != "draft" or scan.files_state != "present":
                raise StoreError("invalid_transition")
            if scan.files_total == 0:
                raise StoreError("scan_has_no_files")
            # web W7: a file still uploading would be left out of the scan, or refused
            # once it is stored; the scan waits for it
            if conn.execute(sa.select(upload_reservations.c.id)
                            .where(upload_reservations.c.scan_id == scan_id)
                            .where(upload_reservations.c.touched_ms
                                   > self.clock() - UPLOAD_RESERVATION_TTL_MS)
                            .limit(1)).first() is not None:
                raise StoreError("uploads_in_progress")
            conn.execute(scans.update().where(scans.c.id == scan_id).values(
                state="queued", config=config, config_hash=config_hash))
            self._event(conn, scan_id, "started", actor)  # PRD S7

    def get_scan(self, scan_id: str) -> dict[str, Any] | None:
        with self._read() as conn:
            row = conn.execute(sa.select(scans).where(scans.c.id == scan_id)).first()
        return dict(row._mapping) if row else None

    def list_scans(self, limit: int = 200) -> list[dict[str, Any]]:
        """Newest first, for the Running Scans screen."""
        with self._read() as conn:
            rows = conn.execute(sa.select(scans).order_by(scans.c.created_ms.desc())
                                .limit(limit)).all()
        return [dict(r._mapping) for r in rows]

    # PRD P2: live counters
    def scan_progress(self, scan_ids: list[str]) -> dict[str, dict[str, int]]:
        """Per scan: files finished (done, failed or not scanned) and findings in
        finished files, in one grouped query. Counts only ever rise while a scan
        runs (ui design 3A): an in-flight file adds nothing until it is done.
        web W98: also the percent the scan's own page shows (read_percent), so a scan
        reads the same in every list."""
        if not scan_ids:
            return {}
        finished = scan_files.c.stage.in_(("done", "failed", "not_scanned"))
        read = scan_files.c.stage.in_(("done", "failed"))
        with self._read() as conn:
            rows: Any = conn.execute(
                sa.select(scan_files.c.scan_id,
                          sa.func.sum(sa.case((finished, 1), else_=0)),
                          sa.func.sum(sa.case((scan_files.c.stage == "done",
                                               scan_files.c.findings_count), else_=0)),
                          sa.func.count(),
                          sa.func.sum(sa.case((read, 1), else_=0)),
                          sa.func.sum(scan_files.c.size_bytes),
                          sa.func.sum(sa.case((read, scan_files.c.size_bytes), else_=0)))
                .where(scan_files.c.scan_id.in_(scan_ids))
                .group_by(scan_files.c.scan_id)).all()
            # the file in hand, as far as it has got (one at a time per scan)
            moving: Any = conn.execute(
                sa.select(scan_files.c.scan_id, scan_files.c.size_bytes,
                          scan_files.c.progress_done, scan_files.c.progress_total)
                .where(scan_files.c.scan_id.in_(scan_ids),
                       scan_files.c.stage.in_(FILE_IN_FLIGHT))).all()
        partial: dict[str, float] = {}
        for scan_id, size, done, total in moving:
            if total and done is not None:
                share = min(done, total) / total
                partial[str(scan_id)] = partial.get(str(scan_id), 0.0) + size * _half_up(share * 100) / 100
        out: dict[str, dict[str, int]] = {}
        for scan_id, done, found, files, files_read, size_all, size_read in rows:
            bytes_read = int(size_read or 0) + partial.get(str(scan_id), 0.0)
            out[str(scan_id)] = {
                "files_finished": int(done or 0), "findings": int(found or 0),
                "percent": read_percent(int(files_read or 0), int(files or 0), bytes_read,
                                        int(size_all or 0))}
        return out

    def list_scan_files(self, scan_id: str) -> list[dict[str, Any]]:
        with self._read() as conn:
            rows = conn.execute(sa.select(scan_files).where(scan_files.c.scan_id == scan_id)
                                .order_by(scan_files.c.ordinal)).all()
        return [dict(r._mapping) for r in rows]

    def list_occurrences(self, scan_file_id: str) -> list[dict[str, Any]]:
        """Current occurrences of a file: those from the run that last scanned it."""
        with self._read() as conn:
            rows = conn.execute(
                sa.select(occurrences)
                .join(scan_files, scan_files.c.id == occurrences.c.scan_file_id)
                .where(occurrences.c.scan_file_id == scan_file_id)
                .where(occurrences.c.run_id == scan_files.c.run_id)
                .order_by(occurrences.c.locus, occurrences.c.locus_start)
            ).all()
        return [dict(r._mapping) for r in rows]

    # PRD S2, S4: pause, resume and stop
    _CONTROL: dict[str, dict[str, tuple[str, str | None]]] = {
        # action -> {from state: (new state, control flag)}
        "pause": {"running": ("pausing", "pause")},
        "resume": {"paused": ("queued", None)},
        # web K3: a running scan shows Stopping until the file in hand is finished.
        "stop": {"queued": ("stopped", None), "paused": ("stopped", None),
                 "running": ("stopping", "stop"), "pausing": ("stopping", "stop"),
                 "stopping": ("stopping", "stop")},
    }

    # PRD S4: stop keeps results so far
    def request_control(self, scan_id: str, action: str, actor: str | None = None,
                        now: bool = False) -> str:
        """Apply a user's Pause / Resume / Stop. A running scan only gets a flag;
        the worker acts on it at its next checkpoint. Returns the new state.
        PRD S7: recorded with the actor. now (a stop by the system, e.g. retention):
        the worker ends the file in hand at once (STOP_NOW) instead of finishing it.
        A second Stop of a stopping scan changes nothing (it may make it STOP_NOW)."""
        if action not in self._CONTROL:
            raise StoreError("invalid_action")
        with self.engine.begin() as conn:
            scan = conn.execute(sa.select(scans.c.state, scans.c.control)
                                .where(scans.c.id == scan_id)).first()
            if scan is None:
                raise StoreError("scan_not_found")
            target = self._CONTROL[action].get(str(scan.state))
            if target is None:
                raise StoreError("invalid_transition")
            state, control = target
            if now and control == "stop":
                control = STOP_NOW
            if scan.state == "stopping" and (not now or scan.control == STOP_NOW):
                return "stopping"  # already stopping (so): nothing changes, nothing recorded
            updated = conn.execute(
                scans.update().where(scans.c.id == scan_id)
                .where(scans.c.state == scan.state)
                .values(state=state, control=control,
                        **({"finished_ms": self.clock()} if state == "stopped" else {}))
            ).rowcount
            if updated != 1:
                raise StoreError("invalid_transition")
            if state == "stopped":
                self._mark_unscanned(conn, scan_id)
            self._event(conn, scan_id, self._control_event(action, str(scan.state), str(state)),
                        actor)
        return str(state)

    @staticmethod
    def _control_event(action: str, before: str, after: str) -> str:
        if action == "pause":
            return "pause_requested"
        if action == "resume":
            return "resumed"
        if before == "queued":
            return "cancelled"
        return "stopped" if after == "stopped" else "stop_requested"

    def _event(self, conn: sa.Connection, scan_id: str, action: str, actor: str | None) -> None:
        """PRD S7, V7: one row of the scan's timeline."""
        if action not in SCAN_EVENTS:
            raise StoreError("invalid_event")
        conn.execute(scan_events.insert().values(
            scan_id=scan_id, action=action, actor=actor, at_ms=self.clock()))

    def long_paused_scans(self, paused_before_ms: int) -> list[str]:
        """web W17 (PRD S6): scans paused since before the given time (their last "paused"
        event), oldest first."""
        last = (sa.select(scan_events.c.scan_id, sa.func.max(scan_events.c.at_ms).label("at"))
                .where(scan_events.c.action == "paused").group_by(scan_events.c.scan_id).subquery())
        with self._read() as conn:
            return [r.id for r in conn.execute(
                sa.select(scans.c.id).join(last, last.c.scan_id == scans.c.id)
                .where(scans.c.state == "paused").where(last.c.at <= paused_before_ms)
                .order_by(last.c.at)).all()]

    NOTICE_ACTIONS = ("completed", "failed", "auto_stopped")

    def notices(self, since_ms: int, limit: int = 20) -> list[dict[str, Any]]:
        """web W17 (PRD P10): upload scans that finished, failed or were stopped after the
        pause limit since the given time, newest first: the scan's id, name, what happened
        and when. Names are the scan's own (no file names, no values)."""
        with self._read() as conn:
            rows = conn.execute(
                sa.select(scan_events.c.scan_id, scans.c.name, scan_events.c.action,
                          scan_events.c.at_ms)
                .join(scans, scans.c.id == scan_events.c.scan_id)
                .where(scan_events.c.action.in_(self.NOTICE_ACTIONS))
                .where(scan_events.c.at_ms > since_ms)
                .order_by(scan_events.c.at_ms.desc(), scan_events.c.id.desc())
                .limit(limit)).all()
        return [dict(r._mapping) for r in rows]

    def record_event(self, scan_id: str, action: str, actor: str | None) -> None:
        """An event that changes nothing else (web W33: a view of a file's original text)."""
        with self.engine.begin() as conn:
            self._event(conn, scan_id, action, actor)

    def file_findings(self, scan_id: str, scan_file_id: str) -> list[dict[str, Any]]:
        """web W33: one file's findings with their resolved decisions (as Preview and
        approval see them), plus what found each and how sure it was. No values."""
        with self._read() as conn:
            resolved = [r for r in self._resolve(conn, scan_id) if r["scan_file_id"] == scan_file_id]
            # One query for the file's current run, never an IN list of every id (a dense
            # file can pass the database's bind-parameter limit; review of PR #9).
            extra = {row.id: row for row in conn.execute(
                sa.select(occurrences.c.id, occurrences.c.detectors, occurrences.c.validation,
                          findings.c.score)
                .join(findings, findings.c.id == occurrences.c.finding_id)
                .join(scan_files, scan_files.c.id == occurrences.c.scan_file_id)
                .where(occurrences.c.scan_file_id == scan_file_id)
                .where(occurrences.c.run_id == scan_files.c.run_id))}
        # An occurrence a rescan replaced between the two reads is left out, not a failure.
        return [{**r, "detectors": row.detectors, "validation": row.validation, "score": row.score}
                for r in resolved if (row := extra.get(r["occurrence_id"])) is not None]

    def scan_events(self, scan_id: str) -> list[dict[str, Any]]:
        """PRD V7: the scan's timeline, oldest first."""
        with self._read() as conn:
            rows = conn.execute(
                sa.select(scan_events.c.action, scan_events.c.actor, scan_events.c.at_ms)
                .where(scan_events.c.scan_id == scan_id)
                .order_by(scan_events.c.id)
            ).all()
        return [dict(r._mapping) for r in rows]

    def scan_control(self, scan_id: str) -> str | None:
        with self._read() as conn:
            return conn.execute(sa.select(scans.c.control)
                                .where(scans.c.id == scan_id)).scalar_one_or_none()

    # PRD S5: a paused scan survives a restart
    def claim_next_scan(self, versions: dict[str, Any], stale_after_ms: int) -> tuple[dict[str, Any], Lease] | None:
        """Take the oldest queued scan and its source lease, or return None.

        A scan left running, pausing or stopping by a worker that died (its lease free or
        stale) is taken over too: otherwise it never finishes and Delete and
        retention refuse it forever. Its unfinished files restart from the
        beginning, and a pause or stop flag still applies at the first checkpoint."""
        cutoff = self.clock() - stale_after_ms
        with self._read() as conn:
            queued = conn.execute(
                sa.select(scans.c.id, scans.c.source_id, scans.c.current_run_id)
                .where(scans.c.state == "queued").order_by(scans.c.created_ms)
            ).all()
            # Checked here first so a live worker's scan doesn't add a skipped run
            # row on every poll.
            orphaned = conn.execute(
                sa.select(scans.c.id, scans.c.source_id, scans.c.current_run_id)
                .join(leases, leases.c.source_id == scans.c.source_id)
                .where(scans.c.state.in_(IN_FLIGHT))
                .where(sa.or_(leases.c.holder_run_id.is_(None),
                              leases.c.heartbeat_ms < cutoff))
                .order_by(scans.c.created_ms)
            ).all()
        candidates = [(row, False) for row in queued] + [(row, True) for row in orphaned]
        for (scan_id, source_id, old_run_id), recovering in candidates:
            scan_id, source_id = str(scan_id), str(source_id)
            run_id, lease = self.start_run(source_id, {"scan_id": scan_id}, versions,
                                           stale_after_ms)
            if lease is None:
                continue
            now = self.clock()
            with self.engine.begin() as conn:
                self._fence(conn, lease)
                if recovering:
                    taken = conn.execute(
                        scans.update().where(scans.c.id == scan_id)
                        .where(scans.c.state.in_(IN_FLIGHT))
                        .where(scans.c.current_run_id == old_run_id)
                        # The dead worker's segment is lost: active time counts only
                        # what a live worker did (PRD P3).
                        .values(current_run_id=run_id, segment_started_ms=now)
                    ).rowcount
                    if taken == 1:
                        unfinished = (scan_files.c.scan_id == scan_id) & scan_files.c.stage.notin_(
                            ("done", "failed", "not_scanned"))
                        # Batches the dead run saved are not results (as release_scan).
                        conn.execute(occurrences.delete()
                                     .where(occurrences.c.run_id == old_run_id)
                                     .where(occurrences.c.scan_file_id.in_(
                                         sa.select(scan_files.c.id).where(unfinished))))
                        conn.execute(scan_files.update().where(unfinished)
                                     .values(stage="queued"))
                else:
                    taken = conn.execute(
                        scans.update().where(scans.c.id == scan_id)
                        .where(scans.c.state == "queued")
                        .values(state="running", control=None, current_run_id=run_id,
                                started_ms=sa.func.coalesce(scans.c.started_ms, now),
                                segment_started_ms=now)  # PRD P3
                    ).rowcount
            if taken == 1:
                if recovering:
                    if self._stopped_attempts(source_id) >= MAX_SCAN_ATTEMPTS:
                        self._give_up(lease, scan_id)
                        continue
                    log.warning("scan recovered from a stopped worker", extra={"scan_id": scan_id})
                claimed = self.get_scan(scan_id)
                if claimed is not None:
                    return claimed, lease
            # Stopped, claimed or deleted between the read and the lease: give the lease back.
            self.finish_run(lease, "cancelled", {})
        return None

    def _stopped_attempts(self, source_id: str) -> int:
        """Runs on this scan's source whose worker stopped mid-scan, since its
        last run that ended normally: a re-scan starts with a clean count."""
        stopped = ("abandoned", "superseded")
        with self._read() as conn:
            last_ended: int | None = conn.execute(
                sa.select(sa.func.max(runs.c.started_ms))
                .where(runs.c.source_id == source_id)
                # Not a run that never started work (skipped_locked, cancelled).
                .where(runs.c.status.notin_((*stopped, "running", "skipped_locked", "cancelled")))
            ).scalar_one()
            query = (sa.select(sa.func.count()).select_from(runs)
                     .where(runs.c.source_id == source_id)
                     .where(runs.c.status.in_(stopped)))
            if last_ended is not None:
                query = query.where(runs.c.started_ms > last_ended)
            return conn.execute(query).scalar_one()

    def _give_up(self, lease: Lease, scan_id: str) -> None:
        with self.engine.begin() as conn:
            self._fence(conn, lease)
            conn.execute(
                scan_files.update().where(scan_files.c.scan_id == scan_id)
                .where(scan_files.c.stage.notin_(("done", "failed", "not_scanned")))
                .values(stage="not_scanned", coverage="not_scanned",
                        coverage_reasons=[RECOVERY_LIMIT_REASON]))
        self.release_scan(lease, scan_id, "failed", error_code="scan_recovery_limit")
        log.error("scan failed: its worker stopped too often", extra={"scan_id": scan_id})

    def set_file_stage(self, lease: Lease, scan_file_id: str, stage: str,
                       started: bool | None = None) -> None:
        """`started`: the file's scan begins now (its start time, its progress cleared); by
        default when the stage is extracting. web W16 (PRD P5): the child's own stage changes
        mid-file (extracting, reading_image) pass started=False."""
        with self.engine.begin() as conn:
            self._fence(conn, lease)
            values: dict[str, Any] = {"stage": stage}
            if started or (started is None and stage == "extracting"):
                values.update(started_ms=self.clock(), progress_done=None, progress_total=None,
                              progress_unit=None)
            conn.execute(scan_files.update().where(scan_files.c.id == scan_file_id)
                         .values(**values))

    def set_file_progress(self, lease: Lease, scan_file_id: str, done: int, total: int,
                          unit: str) -> None:
        """web W16 (PRD P6): how far through the file the scan has got. Fenced."""
        with self.engine.begin() as conn:
            self._fence(conn, lease)
            conn.execute(scan_files.update().where(scan_files.c.id == scan_file_id)
                         .values(progress_done=done, progress_total=total, progress_unit=unit))

    def record_scan_file(
        self,
        lease: Lease,
        scan_file_id: str,
        asset: AssetRecord,
        stored: list[StoredFinding] | None,
        coverage: str,
        coverage_reasons: list[dict[str, Any]],
        error_code: str | None = None,
        removals: list[str] | None = None,
    ) -> int:
        """Persist one upload's outcome in one fenced transaction: its asset row,
        findings (by identity), and one occurrence per distinct position and
        entity (detectors on the same span merge). stored=None records a failure.
        Returns the number of occurrences."""
        now = self.clock()
        with self.engine.begin() as conn:
            self._fence(conn, lease)
            asset_id = self._upsert_asset(conn, lease, asset, scanned=stored is not None)
            merged = self._merge_occurrences(conn, asset_id, lease, scan_file_id, stored or [])
            self._carry_decisions(conn, scan_file_id, merged, lease.run_id)
            conn.execute(occurrences.delete()
                         .where(occurrences.c.scan_file_id == scan_file_id)
                         .where(occurrences.c.run_id == lease.run_id))
            if merged:
                conn.execute(occurrences.insert(), list(merged.values()))
            conn.execute(scan_files.update().where(scan_files.c.id == scan_file_id).values(
                asset_id=asset_id, run_id=lease.run_id,
                stage="done" if stored is not None else "failed",
                coverage=coverage, coverage_reasons=coverage_reasons, error_code=error_code,
                removals=removals,
                findings_count=len(merged), finished_ms=now,
            ))
            return len(merged)

    def _merge_occurrences(self, conn: sa.Connection, asset_id: str, lease: Lease, scan_file_id: str,
                           stored: list[StoredFinding]) -> dict[tuple[Any, ...], dict[str, Any]]:
        """Upsert findings and build one occurrence row per distinct position
        and entity (detectors on the same span merge)."""
        merged: dict[tuple[Any, ...], dict[str, Any]] = {}
        finding_ids = self._upsert_findings(conn, asset_id, stored, lease.run_id)
        for item in stored:
            finding_id = finding_ids[_finding_key(item)]
            locus, locus_start, locus_end = canonical_position(
                item.anchor.path, item.start, item.end)
            key = (locus, locus_start, locus_end, item.entity)
            row = merged.get(key)
            if row is None:
                merged[key] = dict(
                    id=str(uuid.uuid4()), run_id=lease.run_id, scan_file_id=scan_file_id,
                    finding_id=finding_id, locus=locus,
                    locus_start=locus_start, locus_end=locus_end,
                    segment_id=item.segment_id, segment_start=item.start,
                    segment_end=item.end, entity=item.entity,
                    detectors=[item.detector], validation=item.validation,
                    shape=item.shape,  # web K8
                    **dict.fromkeys(DECISION_FIELDS),
                )
            elif item.detector not in row["detectors"]:
                row["detectors"] = sorted([*row["detectors"], item.detector])
        return merged

    def _carry_decisions(self, conn: sa.Connection, scan_file_id: str, merged: dict[tuple[Any, ...], dict[str, Any]],
                         current_run: str, loci: set[str] | None = None) -> None:
        """Carry review decisions over from the file's previous results, matched
        by identity (this upload + canonical position + entity): eng run 2.
        `loci` limits the lookup to the positions of one batch."""
        # The newest earlier run that produced results for this file: usually its
        # current results, but not after a re-scan where the file failed (no
        # occurrences). Never the run being written: after its first batch it
        # holds that batch only, and later batches would copy nothing.
        source_run = conn.execute(
            sa.select(occurrences.c.run_id)
            .join(runs, runs.c.id == occurrences.c.run_id)
            .where(occurrences.c.scan_file_id == scan_file_id)
            .where(occurrences.c.run_id != current_run)
            .order_by(runs.c.started_ms.desc()).limit(1)
        ).scalar_one_or_none()
        if source_run is None:
            return
        query = (
            sa.select(occurrences.c.locus, occurrences.c.locus_start,
                      occurrences.c.locus_end, occurrences.c.entity,
                      *[occurrences.c[f] for f in DECISION_FIELDS])
            .where(occurrences.c.scan_file_id == scan_file_id)
            .where(occurrences.c.run_id == source_run)
            .where(occurrences.c.decision.is_not(None))
        )
        if loci is not None:
            query = query.where(occurrences.c.locus.in_(loci))
        for old in conn.execute(query).all():
            row = merged.get((old.locus, old.locus_start, old.locus_end, old.entity))
            if row is not None:
                row.update({f: getattr(old, f) for f in DECISION_FIELDS})

    def add_file_batch(self, lease: Lease, scan_file_id: str, asset: AssetRecord,
                       stored: list[StoredFinding]) -> int:
        """Save one batch of a file scanned in pieces (Wave 3, ui T11), in one fenced
        transaction. Occurrences merge with those this run already saved for the
        file, so overlapping chunks that found the same value give one row. The
        file's results stay those of its previous run until finish_scan_file;
        a pause or stop before then deletes this run's rows (release_scan).
        Returns the number of new occurrences."""
        with self.engine.begin() as conn:
            self._fence(conn, lease)
            asset_id = self._upsert_asset(conn, lease, asset, scanned=False)
            merged = self._merge_occurrences(conn, asset_id, lease, scan_file_id, stored)
            if not merged:
                return 0
            loci = {key[0] for key in merged}
            existing = conn.execute(
                sa.select(occurrences.c.id, occurrences.c.locus, occurrences.c.locus_start,
                          occurrences.c.locus_end, occurrences.c.entity,
                          occurrences.c.detectors)
                .where(occurrences.c.scan_file_id == scan_file_id)
                .where(occurrences.c.run_id == lease.run_id)
                .where(occurrences.c.locus.in_(loci))
            ).all()
            for old in existing:
                row = merged.pop((old.locus, old.locus_start, old.locus_end, old.entity), None)
                if row is not None:
                    detectors = sorted(set(old.detectors) | set(row["detectors"]))
                    if detectors != sorted(old.detectors):
                        conn.execute(occurrences.update().where(occurrences.c.id == old.id)
                                     .values(detectors=detectors))
            self._carry_decisions(conn, scan_file_id, merged, lease.run_id, loci)
            if merged:
                conn.execute(occurrences.insert(), list(merged.values()))
            return len(merged)

    def finish_scan_file(self, lease: Lease, scan_file_id: str, asset: AssetRecord,
                         coverage: str, coverage_reasons: list[dict[str, Any]],
                         removals: list[str] | None = None,
                         segment_digests: dict[str, str] | None = None,
                         members: list[dict[str, Any]] | None = None) -> int:
        """Make the batches saved by add_file_batch the file's results. Returns
        the number of occurrences."""
        now = self.clock()
        with self.engine.begin() as conn:
            self._fence(conn, lease)
            asset_id = self._upsert_asset(conn, lease, asset, scanned=True)
            count = conn.execute(
                sa.select(sa.func.count()).select_from(occurrences)
                .where(occurrences.c.scan_file_id == scan_file_id)
                .where(occurrences.c.run_id == lease.run_id)
            ).scalar()
            if members:  # web W19: each member's findings, by its place in the archive
                loci: list[str] = list(conn.execute(
                    sa.select(occurrences.c.locus)
                    .where(occurrences.c.scan_file_id == scan_file_id)
                    .where(occurrences.c.run_id == lease.run_id)).scalars().all())
                members = [{**m, "findings": sum(1 for locus in loci
                                                 if locus.startswith(m["locus"] + "/"))}
                           for m in members]
            conn.execute(scan_files.update().where(scan_files.c.id == scan_file_id).values(
                asset_id=asset_id, run_id=lease.run_id, stage="done", coverage=coverage,
                coverage_reasons=coverage_reasons, error_code=None, removals=removals,
                segment_digests=segment_digests, findings_count=count, finished_ms=now,
                members=members or None,
            ))
            return int(count or 0)

    # PRD S3, P8: start and end times kept; a file a system stop or a dead worker cut off
    # is not scanned (stopped) or queued again (paused)
    def release_scan(self, lease: Lease, scan_id: str, state: str,
                     error_code: str | None = None) -> None:
        """End the worker's hold on a scan: paused, stopped, completed or failed.
        Files not yet finished go back to queued (paused) or become not scanned
        (stopped, failed)."""
        if state not in ("paused", "stopped", "completed", "failed"):
            raise StoreError("invalid_transition")
        now = self.clock()
        with self.engine.begin() as conn:
            self._fence(conn, lease)
            unfinished = (scan_files.c.scan_id == scan_id) & scan_files.c.stage.notin_(
                ("done", "failed", "not_scanned"))
            # Batches a file saved before it finished are not its results.
            conn.execute(occurrences.delete()
                         .where(occurrences.c.run_id == lease.run_id)
                         .where(occurrences.c.scan_file_id.in_(
                             sa.select(scan_files.c.id).where(unfinished))))
            if state == "paused":
                conn.execute(scan_files.update().where(unfinished).values(stage="queued"))
            elif state in ("stopped", "failed"):
                self._mark_unscanned(conn, scan_id)
            # PRD P3, P8: this worker's segment is added to the active time.
            active = sa.func.coalesce(scans.c.active_ms, 0) + sa.case(
                (scans.c.segment_started_ms.is_(None), 0),
                else_=now - scans.c.segment_started_ms)
            conn.execute(scans.update().where(scans.c.id == scan_id).values(
                state=state, control=None, error_code=error_code,
                active_ms=active, segment_started_ms=None,
                **({} if state == "paused" else {"finished_ms": now})))
            self._event(conn, scan_id, state, None)  # PRD S7: the scan itself, no actor
            conn.execute(runs.update().where(runs.c.id == lease.run_id).values(
                status=state, finished_ms=now, summary={}, error_code=error_code))
            conn.execute(
                leases.update().where(leases.c.source_id == lease.source_id)
                .where(leases.c.generation == lease.generation)
                .values(holder_run_id=None, heartbeat_ms=None))

    def _mark_unscanned(self, conn: sa.Connection, scan_id: str) -> None:
        conn.execute(
            scan_files.update()
            .where(scan_files.c.scan_id == scan_id)
            .where(scan_files.c.stage.notin_(("done", "failed", "not_scanned")))
            .values(stage="not_scanned", coverage="not_scanned",
                    coverage_reasons=[STOPPED_REASON])
        )

    # --- workers -----------------------------------------------------------------

    def worker_heartbeat(self, worker_id: str, started_ms: int) -> None:
        now = self.clock()
        with self.engine.begin() as conn:
            updated = conn.execute(workers.update().where(workers.c.id == worker_id)
                                   .values(heartbeat_ms=now)).rowcount
            if updated == 0:
                conn.execute(workers.insert().values(id=worker_id, started_ms=started_ms,
                                                     heartbeat_ms=now))

    def worker_last_seen(self) -> int | None:
        with self._read() as conn:
            return conn.execute(sa.select(sa.func.max(workers.c.heartbeat_ms))).scalar()


    # --- review decisions (ui design 3C, eng D22/D27) ----------------------------------

    def requeue_scan(self, scan_id: str, config: dict[str, Any], config_hash: str,
                     only_not_scanned: bool = False, actor: str | None = None) -> None:
        """Scan the same uploads again (e.g. with other settings). Every file is
        queued; its decisions carry over to findings at the same position.
        With only_not_scanned, just the files a stop left unscanned are queued
        ("Scan the Other N Files"); the rest keep their results."""
        with self.engine.begin() as conn:
            updated = conn.execute(
                scans.update().where(scans.c.id == scan_id)
                .where(scans.c.state.in_(("completed", "stopped", "failed")))
                .where(scans.c.files_state == "present")
                .values(state="queued", control=None, config=config, config_hash=config_hash,
                        finished_ms=None, error_code=None,
                        # PRD P8: a full rescan times itself afresh; the remaining files add on.
                        **({} if only_not_scanned else {"active_ms": 0}))
            ).rowcount
            if updated != 1:
                raise StoreError("invalid_transition")
            files = scan_files.update().where(scan_files.c.scan_id == scan_id)
            if only_not_scanned:
                files = files.where(scan_files.c.stage == "not_scanned")
            queued = conn.execute(files.values(stage="queued", error_code=None, progress_done=None,
                                               progress_total=None, progress_unit=None)).rowcount
            if only_not_scanned and not queued:
                raise StoreError("nothing_to_scan")  # rolls the scan row back too
            self._event(conn, scan_id, "rescan_remaining" if only_not_scanned else "rescan",
                        actor)  # PRD S7

    def retry_file(self, scan_id: str, scan_file_id: str, actor: str | None = None) -> None:
        """web W16 (PRD P9): scan one failed file again, with the scan's settings. The scan is
        queued for just that file; the others keep their results. Only a finished scan with
        its files still here, and not while a redaction is queued or running (it would read
        findings that are about to change)."""
        with self.engine.begin() as conn:
            busy = conn.execute(sa.select(redaction_runs.c.id)
                                .where(redaction_runs.c.scan_id == scan_id)
                                .where(redaction_runs.c.state.in_(("queued", "running")))).first()
            if busy is not None:
                raise StoreError("redaction_in_progress")
            failed = conn.execute(
                scan_files.update().where(scan_files.c.id == scan_file_id)
                .where(scan_files.c.scan_id == scan_id).where(scan_files.c.stage == "failed")
                .values(stage="queued", error_code=None, coverage=None, coverage_reasons=[],
                        started_ms=None, finished_ms=None, progress_done=None,
                        progress_total=None, progress_unit=None)).rowcount
            if failed != 1:
                raise StoreError("file_not_failed")  # rolls back
            queued = conn.execute(
                scans.update().where(scans.c.id == scan_id)
                .where(scans.c.state.in_(("completed", "stopped", "failed")))
                .where(scans.c.files_state == "present")
                .values(state="queued", control=None, finished_ms=None, error_code=None)).rowcount
            if queued != 1:
                raise StoreError("invalid_transition")  # rolls the file back too
            self._event(conn, scan_id, "file_retried", actor)  # PRD S7

    def set_redaction_style(self, scan_id: str, style: str, style_options: dict[str, Any],
                            type_styles: dict[str, str] | None = None,
                            actor: str | None = None) -> None:
        """web W32 (K19): a finished scan's redaction job chooses its style after
        detection. Stored in the scan's configuration, so its config hash changes
        and an approval previewed with other options is stale ("Preview again").
        Not while a redaction runs, nor once the files are gone."""
        with self.engine.begin() as conn:
            row = conn.execute(sa.select(scans.c.config).where(scans.c.id == scan_id)
                               .where(scans.c.state.in_(("completed", "stopped")))
                               .where(scans.c.files_state == "present").with_for_update()).first()
            if row is None:
                raise StoreError("invalid_transition")
            busy = conn.execute(sa.select(redaction_runs.c.id)
                                .where(redaction_runs.c.scan_id == scan_id)
                                .where(redaction_runs.c.state.in_(("queued", "running")))).first()
            if busy is not None:
                raise StoreError("redaction_in_progress")
            config = {**row.config, "style": style, "style_options": style_options,
                      "type_styles": type_styles or {}}
            conn.execute(scans.update().where(scans.c.id == scan_id).values(
                config=config,
                config_hash=hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()))
            self._event(conn, scan_id, "redaction_style_set", actor)  # PRD S7

    def set_type_decision(self, scan_id: str, entity: str, decision: str, style: str | None,
                          reason: str | None, actor: str) -> None:
        """A rule for every current and future finding of `entity` in this scan,
        unless a single finding is decided differently. Keep needs a reason."""
        if decision not in ("redact", "keep"):
            raise StoreError("invalid_decision")
        if decision == "keep" and not (reason or "").strip():
            raise StoreError("keep_reason_required")
        values = dict(decision=decision, style=style, reason=reason, decided_by=actor,
                      decided_ms=self.clock())
        with self.engine.begin() as conn:
            # Lock the scan row like record_approval, so a decision can't land
            # between an approval's stale check and its snapshot.
            if conn.execute(sa.select(scans.c.id).where(scans.c.id == scan_id)
                            .with_for_update()).first() is None:
                raise StoreError("scan_not_found")
            updated = conn.execute(
                type_decisions.update().where(type_decisions.c.scan_id == scan_id)
                .where(type_decisions.c.entity == entity).values(**values)).rowcount
            if updated == 0:
                conn.execute(type_decisions.insert().values(scan_id=scan_id, entity=entity,
                                                            **values))
            self._record_decision(conn, scan_id, "type", entity, None, decision, style, reason,
                                  actor)

    def clear_type_decision(self, scan_id: str, entity: str, actor: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(sa.select(scans.c.id).where(scans.c.id == scan_id)
                         .with_for_update()).first()
            removed = conn.execute(type_decisions.delete()
                                   .where(type_decisions.c.scan_id == scan_id)
                                   .where(type_decisions.c.entity == entity)).rowcount
            if removed:
                self._record_decision(conn, scan_id, "type", entity, None, None, None, None,
                                      actor)

    def _record_decision(self, conn: sa.Connection, scan_id: str, kind: str, entity: str,
                         occurrence_id: str | None, decision: str | None, style: str | None,
                         reason: str | None, actor: str) -> None:
        conn.execute(decision_events.insert().values(
            scan_id=scan_id, kind=kind, entity=entity,
            occurrence_id=occurrence_id, action="set" if decision else "cleared",
            decision=decision, style=style, reason=reason, actor=actor,
            created_ms=self.clock()))

    def set_occurrence_decision(self, occurrence_id: str, decision: str | None,
                                style: str | None, reason: str | None, actor: str) -> None:
        """Decide one finding; decision=None hands it back to the type rule."""
        if decision not in (None, "redact", "keep"):
            raise StoreError("invalid_decision")
        if decision == "keep" and not (reason or "").strip():
            raise StoreError("keep_reason_required")
        with self.engine.begin() as conn:
            scan = conn.execute(sa.select(scans.c.id, scans.c.state).where(
                scans.c.id == sa.select(scan_files.c.scan_id)
                .join(occurrences, occurrences.c.scan_file_id == scan_files.c.id)
                .where(occurrences.c.id == occurrence_id).scalar_subquery())
                .with_for_update()).first()
            if scan is None:
                raise StoreError("occurrence_not_found")
            # While the scan runs, its batches are being saved and decisions copied
            # from the current results; a change now could be lost.
            if scan.state in ("queued", *IN_FLIGHT):
                raise StoreError("scan_busy")
            current = (sa.select(scan_files.c.run_id)
                       .where(scan_files.c.id == occurrences.c.scan_file_id).scalar_subquery())
            updated = conn.execute(occurrences.update().where(occurrences.c.id == occurrence_id)
                                   .where(occurrences.c.run_id == current)
                                   .values(decision=decision, decision_style=style,
                                           decision_reason=reason,
                                           decided_by=actor if decision else None,
                                           decided_ms=self.clock() if decision else None)
                                   ).rowcount
            if updated != 1:  # a past run's finding: the preview it came from is stale
                raise StoreError("occurrence_not_current")
            entity: str = conn.execute(sa.select(occurrences.c.entity)
                                  .where(occurrences.c.id == occurrence_id)).scalar_one()
            self._record_decision(conn, scan.id, "finding", entity, occurrence_id, decision,
                                  style, reason, actor)

    def resolve_decisions(self, scan_id: str) -> list[dict[str, Any]]:
        """Effective decision for every current finding of a scan, with
        precedence: the finding's own decision, then its type rule, then the
        default (redact; keep for a finding that needs review). Provenance
        records which one applied."""
        with self._read() as conn:
            return self._resolve(conn, scan_id)

    def _resolve(self, conn: sa.Connection, scan_id: str) -> list[dict[str, Any]]:
        rules = {r.entity: r for r in conn.execute(
            sa.select(type_decisions).where(type_decisions.c.scan_id == scan_id)).all()}
        rows = conn.execute(
            sa.select(occurrences, findings.c.key_id, findings.c.value_digest)
            .join(scan_files, scan_files.c.id == occurrences.c.scan_file_id)
            .join(findings, findings.c.id == occurrences.c.finding_id)
            .where(scan_files.c.scan_id == scan_id)
            .where(occurrences.c.run_id == scan_files.c.run_id)
            .order_by(scan_files.c.ordinal, occurrences.c.locus, occurrences.c.locus_start)
        ).all()
        # Numbered labels (PRD X6): within a data type, each distinct value gets
        # the next number in the order above, and keeps it wherever it appears
        # in the scan. The value is known only by its fingerprint.
        numbers: dict[tuple[Any, ...], int] = {}
        per_entity: dict[str, int] = {}
        resolved = []
        for row in rows:
            value = (row.entity, row.key_id, row.value_digest)
            if value not in numbers:
                per_entity[row.entity] = numbers[value] = per_entity.get(row.entity, 0) + 1
            if row.decision is not None:
                item = (row.decision, row.decision_style, row.decision_reason, "occurrence")
            elif row.entity in rules:
                rule = rules[row.entity]
                item = (rule.decision, rule.style, rule.reason, f"rule:{row.entity}")
            elif row.validation in NEEDS_PERSON:  # web W35: NO_DIGITS too
                # gap T33: a finding the model was unsure of is kept until a reviewer
                # says otherwise; Preview and the results say so.
                item = ("keep", None, None, NEEDS_REVIEW)
            else:
                item = ("redact", None, None, "default")
            decision, style, reason, provenance = item
            resolved.append({"occurrence_id": row.id, "scan_file_id": row.scan_file_id,
                             "entity": row.entity, "locus": row.locus,
                             "locus_start": row.locus_start, "locus_end": row.locus_end,
                             "decision": decision, "style": style, "reason": reason,
                             "provenance": provenance, "label_number": numbers[value]})
        return resolved

    # --- approvals and redaction runs (ui eng D17, D21, D26) ---------------------------
    #
    # An approval is an immutable snapshot of decisions; each gets exactly one
    # redaction run. A new approval supersedes the scan's earlier runs: their
    # outputs stop being downloadable at once and their keys are handed back so
    # the caller deletes them. Runs are fenced by lease_generation, so a worker
    # that lost its claim cannot record anything.

    SNAPSHOT_DIMENSIONS = ("occurrences", "config", "style", "sources")

    def snapshot_hashes(self, scan_id: str, default_style: str) -> dict[str, str]:
        """One hash per dimension of what an approval covers, so a stale check can
        name what changed since the preview (eng run 2, Section 1 #9)."""
        with self._read() as conn:
            return self._snapshot_hashes(conn, scan_id, default_style)[0]

    def _snapshot_hashes(self, conn: sa.Connection, scan_id: str,
                         default_style: str) -> tuple[dict[str, str], list[dict[str, Any]]]:
        scan = conn.execute(sa.select(scans.c.config_hash).where(scans.c.id == scan_id)).first()
        if scan is None:
            raise StoreError("scan_not_found")
        sources = conn.execute(sa.select(scan_files.c.ordinal, scan_files.c.content_sha256)
                               .where(scan_files.c.scan_id == scan_id)
                               .order_by(scan_files.c.ordinal)).all()
        resolved = self._resolve(conn, scan_id)
        hashes = {
            "occurrences": _digest(sorted(r["occurrence_id"] for r in resolved)),
            "config": _digest(scan.config_hash),
            "style": _digest({"default": default_style, "decisions": sorted(
                [r["occurrence_id"], r["decision"], r["style"], r["reason"]]
                for r in resolved)}),
            "sources": _digest([list(row) for row in sources]),
        }
        return hashes, resolved

    def preview_state(self, scan_id: str, default_style: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Snapshot hashes and the resolved decisions they cover, read together, so
        the hashes a preview hands back describe exactly the rows it showed."""
        with self.engine.begin() as conn:
            return self._snapshot_hashes(conn, scan_id, default_style)

    def type_decisions(self, scan_id: str) -> list[dict[str, Any]]:
        with self._read() as conn:
            rows = conn.execute(sa.select(type_decisions)
                                .where(type_decisions.c.scan_id == scan_id)).all()
        return [dict(r._mapping) for r in rows]

    def occurrence_scan_id(self, occurrence_id: str) -> str | None:
        with self._read() as conn:
            return conn.execute(
                sa.select(scan_files.c.scan_id)
                .join(occurrences, occurrences.c.scan_file_id == scan_files.c.id)
                .where(occurrences.c.id == occurrence_id)).scalar_one_or_none()

    def record_approval(self, scan_id: str, approved_by: str, default_style: str,
                        previewed: dict[str, Any], removal_inventory: dict[str, Any]
                        ) -> tuple[str, str, list[str]]:
        """Snapshot the scan's current resolved decisions and queue their run.

        `previewed` holds the hashes the reviewer saw (snapshot_hashes at preview
        time); if any dimension differs now, ApprovalStale names them and nothing
        is stored ("Preview again"). The check and the snapshot share one
        transaction with the scan row locked, so nothing slips in between. A
        Redact without its own style gets `default_style`, so the snapshot
        records exactly what will run.
        Returns (approval id, redaction run id, superseded output keys)."""
        approval_id, run_id, now = str(uuid.uuid4()), str(uuid.uuid4()), self.clock()
        with self.engine.begin() as conn:
            scan = conn.execute(sa.select(scans.c.state, scans.c.files_state,
                                          scans.c.current_run_id, scans.c.config)
                                .where(scans.c.id == scan_id).with_for_update()).first()
            if scan is None:
                raise StoreError("scan_not_found")
            if scan.state not in ("completed", "stopped") or scan.files_state != "present":
                raise StoreError("invalid_transition")
            busy = conn.execute(sa.select(redaction_runs.c.id)
                                .where(redaction_runs.c.scan_id == scan_id)
                                .where(redaction_runs.c.state.in_(("queued", "running")))
                                ).first()
            if busy is not None:
                raise StoreError("redaction_in_progress")
            hashes, resolved = self._snapshot_hashes(conn, scan_id, default_style)
            changed = [d for d in self.SNAPSHOT_DIMENSIONS if previewed.get(d) != hashes[d]]
            if changed:
                raise ApprovalStale(changed)
            rows = [dict(approval_id=approval_id, occurrence_id=r["occurrence_id"],
                         decision=r["decision"],
                         style=effective_style(r["decision"], r["style"], r["entity"],
                                               scan.config, default_style),
                         reason=r["reason"], provenance=r["provenance"],
                         label_number=r["label_number"])
                    for r in resolved]

            old_runs = sa.select(redaction_runs.c.id).where(
                redaction_runs.c.scan_id == scan_id).scalar_subquery()
            superseded = [r.output_key for r in conn.execute(
                sa.select(redaction_files.c.output_key)
                .where(redaction_files.c.run_id.in_(old_runs))
                .where(redaction_files.c.output_key.is_not(None))).all()]
            conn.execute(redaction_files.update().where(redaction_files.c.run_id.in_(old_runs))
                         .values(output_key=None))
            conn.execute(redaction_runs.update().where(redaction_runs.c.scan_id == scan_id)
                         .where(redaction_runs.c.state != "superseded")
                         .values(state="superseded"))

            conn.execute(approvals.insert().values(
                id=approval_id, scan_id=scan_id, run_id=scan.current_run_id,
                approved_by=approved_by, created_ms=now, removal_inventory=removal_inventory,
                # Covered by the "config" hash: the options cannot differ from the preview's.
                style_options=scan.config.get("style_options"),
                **{f"{name}_hash": hashes[name]
                   for name in ("occurrences", "config", "style", "sources")}))
            if rows:
                conn.execute(approval_items.insert(), rows)
            conn.execute(redaction_runs.insert().values(
                id=run_id, scan_id=scan_id, approval_id=approval_id, state="queued",
                created_ms=now))
            file_ids: list[str] = list(conn.execute(sa.select(scan_files.c.id)
                                    .where(scan_files.c.scan_id == scan_id)).scalars().all())
            conn.execute(redaction_files.insert(), [
                dict(run_id=run_id, scan_file_id=f, status="queued") for f in file_ids])
        return approval_id, run_id, superseded

    def claim_redaction_run(self, stale_after_ms: int, versions: dict[str, Any] | None = None
                            ) -> tuple[dict[str, Any], int] | None:
        """Take the oldest queued run, or one whose worker stopped beating.
        Returns (run, generation); unfinished files are redone. web W55: `versions` are the
        claiming worker's, which run the re-scans from here on."""
        now = self.clock()
        with self.engine.begin() as conn:
            candidates = conn.execute(
                sa.select(redaction_runs).where(
                    (redaction_runs.c.state == "queued")
                    | ((redaction_runs.c.state == "running")
                       & (redaction_runs.c.heartbeat_ms < now - stale_after_ms)))
                .order_by(redaction_runs.c.created_ms)).all()
            for run in candidates:
                generation = (run.lease_generation or 0) + 1
                taken = conn.execute(
                    redaction_runs.update().where(redaction_runs.c.id == run.id)
                    .where(redaction_runs.c.state == run.state)
                    .where(redaction_runs.c.lease_generation.is_(None)
                           if run.lease_generation is None
                           else redaction_runs.c.lease_generation == run.lease_generation)
                    .values(state="running", lease_generation=generation, heartbeat_ms=now,
                            started_ms=sa.func.coalesce(redaction_runs.c.started_ms, now),
                            **({"versions": versions} if versions is not None else {}))
                ).rowcount
                if taken != 1:
                    continue
                conn.execute(redaction_files.update()
                             .where(redaction_files.c.run_id == run.id)
                             .where(redaction_files.c.status == "running")
                             .values(status="queued"))
                row = conn.execute(sa.select(redaction_runs)
                                   .where(redaction_runs.c.id == run.id)).first()
                if row is None:  # updated above, in this transaction
                    raise StoreError("redaction_run_not_found")
                return dict(row._mapping), generation
        return None

    def _fence_redaction(self, conn: sa.Connection, run_id: str, generation: int) -> None:
        """Like _fence: refresh the run's heartbeat only while this claim holds."""
        updated = conn.execute(
            redaction_runs.update().where(redaction_runs.c.id == run_id)
            .where(redaction_runs.c.state == "running")
            .where(redaction_runs.c.lease_generation == generation)
            .values(heartbeat_ms=self.clock())
        ).rowcount
        if updated != 1:
            raise LeaseLost()

    def redaction_plan(self, run_id: str) -> list[dict[str, Any]]:
        """Each file of the run with its source details and approved items; each
        item carries the approval's style options."""
        with self._read() as conn:
            run = conn.execute(sa.select(redaction_runs).where(redaction_runs.c.id == run_id)
                               ).first()
            if run is None:
                raise StoreError("redaction_run_not_found")
            files = conn.execute(
                sa.select(redaction_files.c.status, scan_files)
                .join(scan_files, scan_files.c.id == redaction_files.c.scan_file_id)
                .where(redaction_files.c.run_id == run_id)
                .order_by(scan_files.c.ordinal)).all()
            items = conn.execute(
                sa.select(approval_items.c.decision, approval_items.c.style,
                          approval_items.c.label_number,
                          approval_items.c.occurrence_id, occurrences.c.scan_file_id,
                          occurrences.c.locus, occurrences.c.locus_start,
                          occurrences.c.locus_end, occurrences.c.entity,
                          # gap T52a: the value's keyed digest, for the parent's re-scan
                          findings.c.key_id, findings.c.value_digest)
                .join(occurrences, occurrences.c.id == approval_items.c.occurrence_id)
                .join(findings, findings.c.id == occurrences.c.finding_id)
                .where(approval_items.c.approval_id == run.approval_id)).all()
            options: Any = conn.execute(sa.select(approvals.c.style_options)
                                   .where(approvals.c.id == run.approval_id)).scalar_one()
        by_file: dict[str, list[dict[str, Any]]] = {}
        for item in items:
            by_file.setdefault(item.scan_file_id, []).append(
                {**dict(item._mapping), "options": options})
        return [{**dict(f._mapping), "items": by_file.get(f.id, [])} for f in files]

    def redaction_heartbeat(self, run_id: str, generation: int) -> None:
        with self.engine.begin() as conn:
            self._fence_redaction(conn, run_id, generation)

    def record_redaction_file(self, run_id: str, generation: int, scan_file_id: str,
                              status: str, reason_code: str | None,
                              output_key: str | None,
                              residuals: list[dict[str, Any]] | None = None,
                              counts: dict[str, int] | None = None,
                              reason_detail: str | None = None) -> None:
        if status not in ("verified", "not_redacted", "failed"):
            raise StoreError("invalid_status")
        now = self.clock()
        with self.engine.begin() as conn:
            self._fence_redaction(conn, run_id, generation)
            conn.execute(redaction_files.update()
                         .where(redaction_files.c.run_id == run_id)
                         .where(redaction_files.c.scan_file_id == scan_file_id)
                         .values(status=status, reason_code=reason_code, output_key=output_key,
                                 finished_ms=now, residuals=residuals or None, counts=counts,
                                 reason_detail=reason_detail))  # gap T146

    def finish_redaction_run(self, run_id: str, generation: int, state: str,
                             error_code: str | None = None) -> None:
        if state not in ("completed", "failed"):
            raise StoreError("invalid_transition")
        with self.engine.begin() as conn:
            self._fence_redaction(conn, run_id, generation)
            conn.execute(redaction_runs.update().where(redaction_runs.c.id == run_id)
                         .values(state=state, error_code=error_code, finished_ms=self.clock()))

    def current_run(self, scan_id: str) -> dict[str, Any] | None:
        """The scan's newest redaction run that isn't superseded, with its
        approval (who, when) and per-file status. None before any approval.
        Scan Results counts the approved items in SQL (outcome_counts)."""
        return self.current_runs([scan_id]).get(scan_id)

    # web W135: the per-scan reads below for many scans at once, a few queries in all
    def current_runs(self, scan_ids: list[str]) -> dict[str, dict[str, Any]]:
        """current_run for each scan that has one, by scan id."""
        newest: dict[str, Any] = {}
        files: dict[str, dict[str, dict[str, Any]]] = {}
        with self._read() as conn:
            for chunk in _chunks(scan_ids):
                for run in conn.execute(
                        sa.select(redaction_runs, approvals.c.approved_by,
                                  approvals.c.created_ms.label("approved_ms"),
                                  approvals.c.style_options)  # web W13: the log's masked output
                        .join(approvals, approvals.c.id == redaction_runs.c.approval_id)
                        .where(redaction_runs.c.scan_id.in_(chunk))
                        .where(redaction_runs.c.state != "superseded")
                        .order_by(redaction_runs.c.created_ms.desc())).all():
                    newest.setdefault(run.scan_id, run)
            for chunk in _chunks([run.id for run in newest.values()]):
                for f in conn.execute(sa.select(redaction_files)
                                      .where(redaction_files.c.run_id.in_(chunk))).all():
                    files.setdefault(f.run_id, {})[f.scan_file_id] = dict(f._mapping)
        return {scan_id: {**dict(run._mapping), "files": files.get(run.id, {})}
                for scan_id, run in newest.items()}

    def list_scan_files_of(self, scan_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        """list_scan_files for many scans, by scan id (a scan with no file is absent)."""
        out: dict[str, list[dict[str, Any]]] = {}
        with self._read() as conn:
            for chunk in _chunks(scan_ids):
                for r in conn.execute(sa.select(scan_files).where(scan_files.c.scan_id.in_(chunk))
                                      .order_by(scan_files.c.scan_id, scan_files.c.ordinal)).all():
                    out.setdefault(r.scan_id, []).append(dict(r._mapping))
        return out

    @staticmethod
    def _approved_item(approval_ids: list[str]) -> Any:
        """The join to an occurrence's item in its scan's current approval. Each approval holds
        items for its own scan's occurrences only, so one IN over the scans' current approvals
        never gives an occurrence another scan's decision, nor two."""
        return (approval_items.c.occurrence_id == occurrences.c.id) & (
            approval_items.c.approval_id.in_(approval_ids))

    def outcome_counts(self, scan_id: str, approval_id: str | None) -> list[tuple[Any, ...]]:
        """Current findings grouped by (file, entity, approved decision, style
        and whether it was kept only because it needs review), where the decision
        is the given approval's item for that finding or None when the approval
        doesn't cover it: (scan_file_id, entity, decision, style, kept, count), where kept
        says where a Keep came from (kept_because)."""
        return self.outcome_counts_of({scan_id: approval_id}).get(scan_id, [])

    def outcome_counts_of(self, approvals_by_scan: dict[str, str | None]
                          ) -> dict[str, list[tuple[Any, ...]]]:
        """outcome_counts for many scans, each with its approval (None: none), by scan id."""
        kept = kept_because()
        out: dict[str, list[tuple[Any, ...]]] = {}
        with self._read() as conn:
            for chunk in _chunks(list(approvals_by_scan)):
                approved = [a for a in (approvals_by_scan[s] for s in chunk) if a]
                for r in conn.execute(
                        sa.select(scan_files.c.scan_id, occurrences.c.scan_file_id,
                                  occurrences.c.entity, approval_items.c.decision,
                                  approval_items.c.style, kept, sa.func.count())
                        .join(scan_files, scan_files.c.id == occurrences.c.scan_file_id)
                        .outerjoin(approval_items, self._approved_item(approved))
                        .where(scan_files.c.scan_id.in_(chunk))
                        .where(occurrences.c.run_id == scan_files.c.run_id)
                        .group_by(scan_files.c.scan_id, occurrences.c.scan_file_id,
                                  occurrences.c.entity, approval_items.c.decision,
                                  approval_items.c.style, kept)).all():
                    out.setdefault(r[0], []).append(tuple(r[1:]))
        return out

    def outcome_values(self, scan_id: str, approval_id: str | None) -> list[tuple[Any, ...]]:
        """web W12 (PRD R2): the distinct values behind outcome_counts, each known only by
        its keyed digest: (scan_file_id, entity, key_id, value_digest, decision, kept),
        once per value, file and decision. Never a value."""
        return self.outcome_values_of({scan_id: approval_id}).get(scan_id, [])

    def outcome_values_of(self, approvals_by_scan: dict[str, str | None]
                          ) -> dict[str, list[tuple[Any, ...]]]:
        """outcome_values for many scans, each with its approval (None: none), by scan id."""
        kept = kept_because()
        out: dict[str, list[tuple[Any, ...]]] = {}
        with self._read() as conn:
            for chunk in _chunks(list(approvals_by_scan)):
                approved = [a for a in (approvals_by_scan[s] for s in chunk) if a]
                for r in conn.execute(
                        sa.select(scan_files.c.scan_id, occurrences.c.scan_file_id,
                                  occurrences.c.entity, findings.c.key_id,
                                  findings.c.value_digest, approval_items.c.decision, kept)
                        .distinct()
                        .join(scan_files, scan_files.c.id == occurrences.c.scan_file_id)
                        .join(findings, findings.c.id == occurrences.c.finding_id)
                        .outerjoin(approval_items, self._approved_item(approved))
                        .where(scan_files.c.scan_id.in_(chunk))
                        .where(occurrences.c.run_id == scan_files.c.run_id)).all():
                    out.setdefault(r[0], []).append(tuple(r[1:]))
        return out

    def redacted_values(self, scan_id: str, run_id: str, approval_id: str, *,
                        entity: str | None = None, scan_file_id: str | None = None,
                        style: str | None = None, text: str | None = None, offset: int = 0,
                        limit: int | None = None) -> tuple[list[dict[str, Any]], int]:
        """web W13 (PRD R5, X10): one row per current finding the run redacted: approved
        Redact by its approval, in a file whose copy was verified. Shape, place and style
        only, never a value; in file order, then place. Returns (rows, total).
        web W101: `text` narrows to a file name or place holding it (any case); a file name
        and a place are never a value."""
        item = ((approval_items.c.occurrence_id == occurrences.c.id)
                & (approval_items.c.approval_id == approval_id))
        done = ((redaction_files.c.scan_file_id == occurrences.c.scan_file_id)
                & (redaction_files.c.run_id == run_id))
        where = [scan_files.c.scan_id == scan_id,
                 occurrences.c.run_id == scan_files.c.run_id,
                 approval_items.c.decision == "redact",
                 redaction_files.c.status == "verified"]
        if entity is not None:
            where.append(occurrences.c.entity == entity)
        if scan_file_id is not None:
            where.append(occurrences.c.scan_file_id == scan_file_id)
        if style is not None:
            where.append(approval_items.c.style == style)
        if text:
            like = "%" + re.sub(r"([\\%_])", r"\\\1", text.lower()) + "%"
            where.append(sa.or_(sa.func.lower(scan_files.c.display_name).like(like, escape="\\"),
                                sa.func.lower(occurrences.c.locus).like(like, escape="\\")))

        def joined(query: Any) -> Any:
            return (query.select_from(occurrences)
                    .join(scan_files, scan_files.c.id == occurrences.c.scan_file_id)
                    .join(approval_items, item).join(redaction_files, done)
                    .where(*where))
        with self._read() as conn:
            total: int = conn.execute(joined(sa.select(sa.func.count()))).scalar_one()
            query = joined(sa.select(
                occurrences.c.id, occurrences.c.scan_file_id, scan_files.c.display_name,
                scan_files.c.extension, occurrences.c.entity, occurrences.c.shape, occurrences.c.locus,
                approval_items.c.style, approval_items.c.label_number,
                redaction_files.c.finished_ms)).order_by(
                scan_files.c.ordinal, occurrences.c.locus, occurrences.c.locus_start,
                occurrences.c.entity, occurrences.c.id).offset(offset)
            if limit is not None:
                query = query.limit(limit)
            rows = [dict(r._mapping) for r in conn.execute(query).all()]
        return rows, total

    def latest_redaction(self, scan_id: str) -> dict[str, Any] | None:
        """The scan's latest completed run, its approval, and per-file results
        (ui eng D26: downloads come from this run only)."""
        with self._read() as conn:
            run = conn.execute(
                sa.select(redaction_runs, approvals.c.approved_by,
                          approvals.c.created_ms.label("approved_ms"))
                .join(approvals, approvals.c.id == redaction_runs.c.approval_id)
                .where(redaction_runs.c.scan_id == scan_id)
                .where(redaction_runs.c.state == "completed")
                .order_by(redaction_runs.c.created_ms.desc())).first()
            if run is None:
                return None
            files = conn.execute(
                sa.select(redaction_files, scan_files.c.display_name, scan_files.c.ordinal)
                .join(scan_files, scan_files.c.id == redaction_files.c.scan_file_id)
                .where(redaction_files.c.run_id == run.id)
                .order_by(scan_files.c.ordinal)).all()
        return {**dict(run._mapping), "files": [dict(f._mapping) for f in files]}


    def redaction_receipt(self, scan_id: str, scan_file_id: str,
                          run_id: str | None = None) -> dict[str, Any] | None:
        """web W55: what a receipt is built from, for one file of a redaction run (the latest
        that is not superseded, or `run_id`). Only rows that Delete Scan Files Now keeps:
        the run, its approval, the file's row with its frozen counts and residuals, the
        scan's name and the detection run's versions. None when there is no such file."""
        with self._read() as conn:
            query = (sa.select(redaction_runs, approvals.c.approved_by,
                               approvals.c.created_ms.label("approved_ms"))
                     .join(approvals, approvals.c.id == redaction_runs.c.approval_id)
                     .where(redaction_runs.c.scan_id == scan_id))
            # the latest is never a superseded run; one asked for by id may be
            query = (query.where(redaction_runs.c.id == run_id) if run_id is not None
                     else query.where(redaction_runs.c.state != "superseded"))
            run = conn.execute(query.order_by(redaction_runs.c.created_ms.desc())).first()
            if run is None:
                return None
            file = conn.execute(
                sa.select(redaction_files, scan_files.c.display_name, scan_files.c.ordinal)
                .join(scan_files, scan_files.c.id == redaction_files.c.scan_file_id)
                .where(redaction_files.c.run_id == run.id)
                .where(redaction_files.c.scan_file_id == scan_file_id)).first()
            if file is None:
                return None
            scan = conn.execute(sa.select(scans.c.name, scans.c.files_state, scans.c.current_run_id)
                                .where(scans.c.id == scan_id)).one()
            detection = conn.execute(sa.select(runs.c.versions).where(runs.c.id == scan.current_run_id)
                                     ).scalar() if scan.current_run_id else None
        return {"run": dict(run._mapping), "file": dict(file._mapping), "scan_name": scan.name,
                "files_deleted": scan.files_state == "deleted", "detection_versions": detection}

    # --- deleting files: on request (ui eng D23) and at expiry (ui eng D6) ----------------
    #
    # Only an idle scan's files can be deleted: draft, paused, stopped, completed
    # or failed, with no redaction queued or running. Deleting takes the scan's
    # source lease, so no worker can be inside it; a paused scan becomes stopped.
    # files_state goes present -> deleting -> deleted; a crash in between leaves
    # "deleting", which the next attempt (or the retention sweep) finishes.

    IDLE_STATES = ("draft", "paused", "stopped", "completed", "failed")

    def begin_delete(self, scan_id: str, stale_after_ms: int) -> Lease:
        with self._read() as conn:
            scan = conn.execute(sa.select(scans.c.source_id, scans.c.files_state)
                                .where(scans.c.id == scan_id)).first()
        if scan is None:
            raise StoreError("scan_not_found")
        if scan.files_state == "deleted":
            raise StoreError("files_already_deleted")
        _run_id, lease = self.start_run(scan.source_id, {"scan_id": scan_id, "action": "delete"},
                                        {}, stale_after_ms)
        if lease is None:
            raise StoreError("scan_busy")
        try:
            with self.engine.begin() as conn:
                self._fence(conn, lease)
                # Lock the scan row first, as record_approval does: otherwise (on
                # Postgres) an approval can commit between the check below and the
                # update, and its redaction writes an output after the files go.
                conn.execute(sa.select(scans.c.id).where(scans.c.id == scan_id)
                             .with_for_update()).first()
                busy = conn.execute(sa.select(redaction_runs.c.id)
                                    .where(redaction_runs.c.scan_id == scan_id)
                                    .where(redaction_runs.c.state.in_(("queued", "running")))
                                    ).first()
                if busy is not None:
                    raise StoreError("scan_busy")
                taken = conn.execute(
                    scans.update().where(scans.c.id == scan_id)
                    .where(scans.c.state.in_(self.IDLE_STATES))
                    .values(files_state="deleting", control=None,
                            state=sa.case((scans.c.state == "paused", "stopped"),
                                          else_=scans.c.state))
                ).rowcount
                if taken != 1:
                    raise StoreError("scan_busy")
                conn.execute(scan_files.update().where(scan_files.c.scan_id == scan_id)
                             .where(scan_files.c.stage == "queued")
                             .values(stage="not_scanned", coverage="not_scanned",
                                     coverage_reasons=[STOPPED_REASON]))
        except StoreError:
            self.finish_run(lease, "cancelled", {})
            raise
        return lease

    def finish_delete(self, lease: Lease, scan_id: str, snapshot: dict[str, Any] | None = None,
                      actor: str | None = None) -> None:
        """After the stored objects are gone: drop occurrence positions and the
        approval items that point at them, unlink outputs, mark files deleted.
        Approvals and run records stay as the audit trail; `snapshot` (the
        results counts taken just before) keeps Scan Results' numbers."""
        with self.engine.begin() as conn:
            self._fence(conn, lease)
            # PRD S7: once the objects are gone, so a retried delete is recorded once.
            self._event(conn, scan_id, "files_deleted", actor)
            file_ids = sa.select(scan_files.c.id).where(scan_files.c.scan_id == scan_id)
            occurrence_ids = sa.select(occurrences.c.id).where(
                occurrences.c.scan_file_id.in_(file_ids))
            conn.execute(approval_items.delete()
                         .where(approval_items.c.occurrence_id.in_(occurrence_ids)))
            conn.execute(occurrences.delete().where(occurrences.c.scan_file_id.in_(file_ids)))
            conn.execute(redaction_files.update()
                         .where(redaction_files.c.scan_file_id.in_(file_ids))
                         .values(output_key=None))
            # Upload names are masked by pattern rules only (a person's name can
            # remain): none survives deletion (decided 2026-11-14). "File N.<ext>"
            # by upload order, in the rows and in the Results snapshot.
            renamed = {row.id: f"File {n}{row.extension}" for n, row in enumerate(conn.execute(
                sa.select(scan_files.c.id, scan_files.c.extension)
                .where(scan_files.c.scan_id == scan_id).order_by(scan_files.c.ordinal)), start=1)}
            for file_id, name in renamed.items():
                conn.execute(scan_files.update().where(scan_files.c.id == file_id)
                             .values(display_name=name))
            if snapshot:
                snapshot = {**snapshot, "files": [
                    {**f, "name": renamed.get(f.get("file_id"), f.get("name"))}
                    for f in snapshot.get("files", [])]}
            conn.execute(scans.update().where(scans.c.id == scan_id)
                         .values(files_state="deleted", files_deleted_ms=self.clock(),
                                 **({"results_snapshot": snapshot} if snapshot else {})))
        self.finish_run(lease, "completed", {})

    def expired_scans(self) -> list[dict[str, Any]]:
        with self._read() as conn:
            rows = conn.execute(sa.select(scans).where(scans.c.expires_ms <= self.clock())
                                .where(scans.c.files_state != "deleted")).all()
        return [dict(r._mapping) for r in rows]


class UploadSession(NamedTuple):
    """A file sent in pieces (web W20): where its object is and what it will be called."""
    storage_key: str
    display_name: str  # masked before it gets here
    extension: str


@dataclass(frozen=True)
class UploadedFile:
    display_name: str  # masked before it gets here
    extension: str
    size_bytes: int
    content_sha256: str
    storage_key: str
