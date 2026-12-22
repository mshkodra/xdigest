"""Candidate handles for the weekly review (section 8, rule 1)."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta

from xdigest.db import iso, parse_iso


def note(
    conn: sqlite3.Connection, handle: str, source: str, now: datetime, cooldown_days: int
) -> str:
    """Record `handle` as a candidate from `source`. Returns 'added', 'seen', 'tracked',
    or 'cooling' (benched less than `cooldown_days` ago)."""
    acct = conn.execute(
        "SELECT tier, tier_changed_at FROM accounts WHERE handle = ? COLLATE NOCASE", (handle,)
    ).fetchone()
    if acct and acct[0] != "bench":
        return "tracked"
    if acct and parse_iso(acct[1]) > now - timedelta(days=cooldown_days):
        return "cooling"
    row = conn.execute(
        "SELECT sources FROM candidates WHERE handle = ? COLLATE NOCASE", (handle,)
    ).fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO candidates (handle, first_seen_at, sources, status) "
            "VALUES (?, ?, ?, 'new')",
            (handle, iso(now), json.dumps([source])),
        )
        return "added"
    sources = json.loads(row[0])
    if source not in sources:
        conn.execute(
            "UPDATE candidates SET sources = ? WHERE handle = ? COLLATE NOCASE",
            (json.dumps([*sources, source]), handle),
        )
    return "seen"
