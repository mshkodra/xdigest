"""Writes to the account list. Callers must hold an approved proposal or an owner command."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from xdigest.db import iso


def insert(
    conn: sqlite3.Connection,
    *,
    user_id: str,
    handle: str,
    display_name: str | None,
    tier: str,
    source: str,
    now: datetime,
) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO accounts (user_id, handle, display_name, tier, source, added_at, "
        "tier_changed_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (user_id, handle, display_name, tier, source, iso(now), iso(now)),
    )
