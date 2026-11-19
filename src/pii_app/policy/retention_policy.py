"""Retention rules for scheduled sources (gap W5, A5, O3).

A job names a rules file with `retention_rules_ref`:

    version: 1
    rules:
      - name: payroll-7y
        keep_days: 2555
        clock: mtime                # a file's modification time
        entities: [IN_PAN, BANK_ACCOUNT]   # optional: only assets holding one of these
      - name: leads-2y
        keep_days: 730
        clock: column:created_at    # a table's date column, on the rows read
      - name: contracts-10y
        keep_days: 3650
        clock: doc_created          # the date a PDF, DOCX or XLSX file records as its creation

Every run evaluates every rule against every asset with the run's date, including
assets skipped as unchanged, so an asset crosses its limit without changing (gap O3).
A result is a candidate for review, never a deletion instruction:

  exceeds            the asset (file clock) or some rows read (column clock) are
                     older than keep_days
  within             not older
  not_verified       a column clock on a partial read (a sampled table): no row
                     read is older, but the rows not read were not checked
  clock_unavailable  the asset has no such clock (a column the table lacks, a file
                     clock on a table, a file that records no creation date, or one
                     dated after the run); reported, never treated as within

On a partial read, a rule's `entities` match the entities earlier reads found as
well (jobs.py carries them in retention_entities), as the asset's tier does: a
sample that misses a value does not show it is gone.

`doc_created` is the creation date a file records (extract/properties.py): a PDF's
/CreationDate, a DOCX or XLSX core property. Whoever wrote the file chose it, so it
is untrusted: a date after the run's date is no clock. Column counts come from the
rows read, so on a sampled table they are counts in the sample.
"""

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

DAY_MS = 86_400_000


class RetentionConfigError(Exception):
    """Invalid rules file. Carries field locations only, never values."""

    def __init__(self, code: str, fields: list[str] | None = None):
        self.code = code
        self.fields = fields or []
        super().__init__(code)


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
    keep_days: int = Field(ge=1, le=36_500)
    clock: str
    entities: list[str] | None = None

    @field_validator("clock")
    @classmethod
    def _clock(cls, value: str) -> str:
        if value in ("mtime", "doc_created") or (
                value.startswith("column:") and len(value) > len("column:")):
            return value
        raise ValueError("clock must be mtime, doc_created or column:<name>")

    @property
    def column(self) -> str | None:
        return self.clock[len("column:"):] if self.clock.startswith("column:") else None


class RulesFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1]
    rules: list[Rule] = Field(min_length=1)

    @field_validator("rules")
    @classmethod
    def _unique(cls, rules: list[Rule]) -> list[Rule]:
        names = [rule.name for rule in rules]
        if len(set(names)) != len(names):
            raise ValueError("rule names must be unique")
        return rules


def load_rules(path: str) -> list[Rule]:
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except OSError:
        raise RetentionConfigError("retention_rules_unreadable") from None
    except yaml.YAMLError:
        raise RetentionConfigError("retention_rules_not_yaml") from None
    try:
        return RulesFile.model_validate(raw).rules
    except ValidationError as exc:
        fields = sorted({".".join(str(p) for p in error["loc"]) for error in exc.errors()})
        raise RetentionConfigError("retention_rules_invalid", fields) from None


def _as_ms(value: object) -> int | None:
    """A database value as epoch ms, or None when it is not a date."""
    if isinstance(value, datetime):
        moment = value if value.tzinfo else value.replace(tzinfo=UTC)
        return int(moment.timestamp() * 1000)
    if isinstance(value, date):
        return int(datetime(value.year, value.month, value.day, tzinfo=UTC).timestamp() * 1000)
    if isinstance(value, str):
        try:
            return _as_ms(datetime.fromisoformat(value.strip()))
        except ValueError:
            return None
    return None


def column_counts(rules: list[Rule], header: list[str], rows: list[tuple[Any, ...]],
                  now_ms: int) -> dict[str, dict[str, int]]:
    """For each column-clock rule whose column the table has: how many of the
    rows read are older than keep_days, and how many held a readable date."""
    counts = {}
    for rule in rules:
        if rule.column is None or rule.column not in header:
            continue
        index = header.index(rule.column)
        stamps = [ms for ms in (_as_ms(row[index]) for row in rows) if ms is not None]
        limit = now_ms - rule.keep_days * DAY_MS
        counts[rule.name] = {"rows_over": sum(1 for ms in stamps if ms < limit),
                             "rows_dated": len(stamps)}
    return counts


def evaluate(rules: list[Rule], metadata: dict[str, Any], entities: set[str], now_ms: int,
             complete: bool = True) -> list[dict[str, Any]]:
    """The rules that apply to one asset, each with its result. complete: every
    row or byte that could hold a value was read (diff.complete_read)."""
    results = []
    for rule in rules:
        if rule.entities is not None and not entities & set(rule.entities):
            continue
        result = {"rule": rule.name, "keep_days": rule.keep_days}
        if rule.column is None:
            modified = metadata.get("modified_ms" if rule.clock == "mtime" else "created_ms")
            if modified is None or (rule.clock == "doc_created" and modified > now_ms):
                results.append({**result, "status": "clock_unavailable"})
                continue
            age_days = (now_ms - modified) // DAY_MS
            status = "exceeds" if age_days > rule.keep_days else "within"
            results.append({**result, "status": status, "age_days": age_days})
            continue
        counts = metadata.get("retention_rows", {}).get(rule.name)
        if counts is None or counts["rows_dated"] == 0:
            results.append({**result, "status": "clock_unavailable"})
            continue
        status = "exceeds" if counts["rows_over"] else "within" if complete else "not_verified"
        results.append({**result, "status": status, **counts})
    return results


def exceeded(results: list[dict[str, Any]]) -> list[str]:
    return [item["rule"] for item in results if item["status"] == "exceeds"]
