"""Digest times in the owner's time zone."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from xdigest.config import Settings
from xdigest.db import iso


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


def last_slot(now: datetime, settings: Settings) -> datetime:
    """The latest scheduled digest time at or before `now`, in the schedule time zone."""
    local = now.astimezone(settings.tz)
    best = None
    for day in range(0, 8):
        date = (local - timedelta(days=day)).date()
        for t in settings.schedule.runs:
            hh, mm = (int(x) for x in t.split(":"))
            slot = datetime(date.year, date.month, date.day, hh, mm, tzinfo=settings.tz)
            if slot <= local and (best is None or slot > best):
                best = slot
        if best is not None:
            return best
    raise AssertionError("schedule.runs produced no past time")  # unreachable: runs non-empty


def due(conn: sqlite3.Connection, now: datetime, settings: Settings) -> tuple[bool, str]:
    """Whether a scheduled attempt should run the digest, and why.

    GitHub drops or delays scheduled jobs, so each slot is attempted several times. The first
    attempt that finds no digest sent since the slot runs; later ones skip. Past
    `schedule.catch_up_hours` after the slot, attempts skip and the next slot covers the gap.
    """
    slot = last_slot(now, settings)
    label = short(slot)
    sent = conn.execute(
        "SELECT MAX(sent_at) FROM digests WHERE sent_at >= ?", (iso(slot),)
    ).fetchone()[0]
    if sent:
        return False, f"the {label} digest was already sent at {sent}"
    if now - slot > timedelta(hours=settings.schedule.catch_up_hours):
        return False, f"more than {settings.schedule.catch_up_hours} h past the {label} slot"
    return True, f"the {label} digest has not been sent"
