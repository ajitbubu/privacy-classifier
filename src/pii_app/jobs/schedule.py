"""Scan schedules for sources saved in the web UI (web W93).

A schedule is a start date and time in a time zone (the person's, as their browser names it), then
a repeat: once, every N hours, every N days at the start's time, every N weeks on chosen weekdays
at that time, or every N months on the start's day (the month's last day when it has fewer).
Days, weeks and months keep the wall-clock time across daylight saving; hours are exact periods.

`next_after(schedule, after_ms)` is the first scan strictly after a moment. The worker asks it for
the next scan after a source's last scan (or after the schedule was saved): when that is in the
past, the source is due, so a scan missed while nothing ran happens once, then the schedule goes
on from there.
"""

import calendar
from datetime import date, datetime, time, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

HOUR_MS = 3_600_000


class ScanSchedule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: str = Field(description="The first scan, YYYY-MM-DDTHH:MM in tz")
    repeat: Literal["once", "hours", "days", "weeks", "months"]
    every: int = Field(1, ge=1, le=999)
    days: list[int] | None = Field(None, description="weeks only: 0 Monday ... 6 Sunday")
    tz: str = Field(max_length=64)

    @field_validator("start")
    @classmethod
    def _start(cls, value: str) -> str:
        try:
            parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M")
        except ValueError:
            raise ValueError("start must be YYYY-MM-DDTHH:MM") from None
        return parsed.strftime("%Y-%m-%dT%H:%M")

    @field_validator("tz")
    @classmethod
    def _tz(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("unknown time zone") from None
        return value

    @model_validator(mode="after")
    def _days(self) -> "ScanSchedule":
        if self.days is not None:
            if self.repeat != "weeks":
                raise ValueError("days apply to a weekly schedule only")
            if not self.days or len(set(self.days)) != len(self.days) \
                    or any(not 0 <= day <= 6 for day in self.days):
                raise ValueError("days must be distinct weekdays, 0 (Monday) to 6 (Sunday)")
            self.days = sorted(self.days)
        return self


def _at(day: date, clock: time, tz: ZoneInfo) -> int:
    return int(datetime.combine(day, clock, tzinfo=tz).timestamp() * 1000)


def _add_months(day: date, months: int) -> date:
    month0 = day.month - 1 + months
    year, month = day.year + month0 // 12, month0 % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def next_after(schedule: dict[str, Any], after_ms: int) -> int | None:
    """The first scan strictly after `after_ms`, or None when there is none (a past once)."""
    tz = ZoneInfo(schedule["tz"])
    local = datetime.strptime(schedule["start"], "%Y-%m-%dT%H:%M")
    first_day, clock = local.date(), local.time()
    start_ms = _at(first_day, clock, tz)
    repeat, every = schedule["repeat"], int(schedule.get("every") or 1)
    if repeat == "once":
        return start_ms if start_ms > after_ms else None
    if repeat == "hours":
        period = every * HOUR_MS
        if after_ms < start_ms:
            return start_ms
        return start_ms + ((after_ms - start_ms) // period + 1) * period
    after_day = datetime.fromtimestamp(after_ms / 1000, tz).date()
    if repeat == "days":
        k = max(0, (after_day - first_day).days // every - 1)
        while True:
            when = _at(first_day + timedelta(days=k * every), clock, tz)
            if when > after_ms:
                return when
            k += 1
    if repeat == "weeks":
        days = schedule.get("days") or [first_day.weekday()]
        monday = first_day - timedelta(days=first_day.weekday())
        k = max(0, (after_day - monday).days // (7 * every) - 1)
        while True:
            week = monday + timedelta(weeks=k * every)
            for day in sorted(days):
                when = _at(week + timedelta(days=day), clock, tz)
                if when >= start_ms and when > after_ms:
                    return when
            k += 1
    # months
    k = max(0, ((after_day.year - first_day.year) * 12 + after_day.month - first_day.month)
            // every - 1)
    while True:
        when = _at(_add_months(first_day, k * every), clock, tz)
        if when > after_ms:
            return when
        k += 1
