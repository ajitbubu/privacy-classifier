"""Scan schedules (web W93): a start date and time in a time zone, then once, every N hours, days,
weeks (on chosen days) or months; the next scan after a moment, wall-clock times kept across
daylight saving."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from pii_app.jobs.schedule import ScanSchedule, next_after

NY = "America/New_York"


def ms(text: str, tz: str = NY) -> int:
    return int(datetime.fromisoformat(text).replace(tzinfo=ZoneInfo(tz)).timestamp() * 1000)


def sched(**kw):
    return ScanSchedule(**{"tz": NY, **kw}).model_dump()


# web W93
def test_once_runs_at_its_start_and_never_again():
    s = sched(start="2026-12-02T02:00", repeat="once")
    assert next_after(s, ms("2026-12-01T12:00")) == ms("2026-12-02T02:00")
    assert next_after(s, ms("2026-12-02T02:00")) is None


# web W93
def test_every_n_hours_from_the_start():
    s = sched(start="2026-12-02T02:00", repeat="hours", every=6)
    assert next_after(s, ms("2026-12-01T00:00")) == ms("2026-12-02T02:00")
    assert next_after(s, ms("2026-12-02T02:01")) == ms("2026-12-02T08:00")
    assert next_after(s, ms("2026-12-05T09:00")) == ms("2026-12-05T14:00")


# web W93: the time of day holds across a daylight-saving change (US: 8 March 2026)
def test_every_day_keeps_its_wall_clock_time():
    s = sched(start="2026-03-06T09:00", repeat="days")
    assert next_after(s, ms("2026-03-08T00:00")) == ms("2026-03-08T09:00")
    assert next_after(s, ms("2026-03-08T00:00")) - next_after(s, ms("2026-03-07T00:00")) \
        == 23 * 3_600_000  # the clocks went forward an hour that night
    every3 = sched(start="2026-12-01T22:30", repeat="days", every=3)
    assert next_after(every3, ms("2026-12-01T22:30")) == ms("2026-12-04T22:30")


# web W93: every 2 weeks on Monday and Thursday, counted from the week the schedule starts
def test_every_n_weeks_on_chosen_days():
    s = sched(start="2026-12-02T08:00", repeat="weeks", every=2, days=[0, 3])  # a Wednesday
    assert next_after(s, ms("2026-12-01T00:00")) == ms("2026-12-03T08:00")  # not Mon 30 Nov
    assert next_after(s, ms("2026-12-03T08:00")) == ms("2026-12-14T08:00")
    assert next_after(s, ms("2026-12-14T08:00")) == ms("2026-12-17T08:00")
    weekly = sched(start="2026-12-02T08:00", repeat="weeks")  # no days: the start's weekday
    assert next_after(weekly, ms("2026-12-02T08:00")) == ms("2026-12-09T08:00")


# web W93: a day the month lacks is its last day, and the next month goes back to the start's day
def test_every_n_months_on_the_start_day():
    s = sched(start="2027-01-31T06:00", repeat="months")
    assert next_after(s, ms("2027-01-31T06:00")) == ms("2027-02-28T06:00")
    assert next_after(s, ms("2027-02-28T06:00")) == ms("2027-03-31T06:00")
    quarterly = sched(start="2026-12-15T06:00", repeat="months", every=3)
    assert next_after(quarterly, ms("2026-12-15T06:00")) == ms("2027-03-15T06:00")


# web W93: a scan missed while nothing ran is the next one after the last scan, not skipped
def test_a_missed_scan_is_due_once():
    s = sched(start="2026-12-01T02:00", repeat="days")
    assert next_after(s, ms("2026-12-01T03:00")) == ms("2026-12-02T02:00")  # due on 4 Dec too


# web W93
@pytest.mark.parametrize("bad", [
    {"start": "2026-12-02T02:00", "repeat": "days", "tz": "Mars/Olympus"},
    {"start": "tomorrow", "repeat": "days", "tz": NY},
    {"start": "2026-12-02T02:00", "repeat": "days", "days": [1], "tz": NY},
    {"start": "2026-12-02T02:00", "repeat": "weeks", "days": [], "tz": NY},
    {"start": "2026-12-02T02:00", "repeat": "weeks", "days": [7], "tz": NY},
    {"start": "2026-12-02T02:00", "repeat": "weeks", "days": [1, 1], "tz": NY},
    {"start": "2026-12-02T02:00", "repeat": "days", "every": 0, "tz": NY},
    {"start": "2026-12-02T02:00", "repeat": "yearly", "tz": NY},
    {"start": "2026-12-02T02:00", "repeat": "days", "tz": NY, "colour": "red"},
])
def test_a_schedule_that_cannot_run_is_refused(bad):
    with pytest.raises(ValidationError):
        ScanSchedule(**bad)
