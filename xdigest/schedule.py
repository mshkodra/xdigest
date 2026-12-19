"""Digest times in the owner's time zone."""

from __future__ import annotations

from datetime import datetime, timedelta

from xdigest.config import Settings


def next_run(now: datetime, settings: Settings) -> datetime:
    """The next scheduled digest strictly after `now`, in the schedule time zone."""
    local = now.astimezone(settings.tz)
    times = sorted(settings.schedule.runs)
    for day in range(8):
        date = (local + timedelta(days=day)).date()
        for t in times:
            hh, mm = (int(x) for x in t.split(":"))
            candidate = datetime(date.year, date.month, date.day, hh, mm, tzinfo=settings.tz)
            if candidate > local:
                return candidate
    raise AssertionError("schedule.runs produced no future time")  # unreachable: runs non-empty


def short(dt: datetime) -> str:
    """'Fri 17:00' style label used in digest headers and footers."""
    return dt.strftime("%a %H:%M")
