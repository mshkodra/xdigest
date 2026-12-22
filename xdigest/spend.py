"""`xdigest spend`: this month's spend by provider, projection, and numbers to reconcile."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from xdigest.config import Settings
from xdigest.db import iso, parse_iso
from xdigest.pipeline import budget

NAMES = {"x": "X API", "xai": "xAI", "llm": "LLM"}


def report(conn: sqlite3.Connection, settings: Settings, now: datetime) -> str:
    a = budget.assess(conn, settings, now)
    b = settings.budget_usd
    limits = {"x": b.x, "xai": b.xai, "llm": b.llm}
    lines = [f"Spend this month: {sum(a.mtd.values()):.2f} of {b.total:g} USD."]
    for p, name in NAMES.items():
        line = f"{name}: {a.mtd[p]:.2f} of {limits[p]:g} USD, projected {a.projected[p]:.2f}"
        lines.append(line + (f" (budget level {a.level})." if p == "x" else "."))

    since = iso(now - timedelta(hours=48))
    rows = conn.execute(
        "SELECT kind, SUM(units), SUM(cost_usd) FROM spend_ledger "
        "WHERE provider = 'x' AND ts >= ? GROUP BY kind ORDER BY kind",
        (since,),
    ).fetchall()
    if rows:
        parts = ", ".join(f"{int(units)} {kind.replace('_', ' ')}s" for kind, units, _ in rows)
        cost = sum(r[2] for r in rows)
        lines.append(
            f"X API, last 48 hours: {cost:.3f} USD for {parts}. "
            "Compare with the usage page in the X Developer Console."
        )

    rate = posts_per_account_day(conn, now)
    if rate is not None:
        lines.append(f"Posts per account per day: {rate:.1f} (design assumes 3).")
    return "\n".join(lines)


def posts_per_account_day(conn: sqlite3.Connection, now: datetime) -> float | None:
    """API-lane posts per fetched account per day since the first fetch (at least one day)."""
    first, accounts = conn.execute(
        "SELECT MIN(ts), COUNT(DISTINCT json_extract(meta, '$.handle')) FROM spend_ledger "
        "WHERE provider = 'x' AND kind = 'post_read'"
    ).fetchone()
    if not accounts:
        return None
    posts = conn.execute("SELECT COUNT(*) FROM posts WHERE lane = 'api'").fetchone()[0]
    days = max((now - parse_iso(first)).total_seconds() / 86400, 1.0)
    return posts / accounts / days
