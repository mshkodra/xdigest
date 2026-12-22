"""The spend ledger: one row per billable call, written before the run continues."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from xdigest.config import Settings
from xdigest.db import iso
from xdigest.models import Usage


def record(
    conn: sqlite3.Connection,
    *,
    run_id: int | None,
    now: datetime,
    provider: str,
    kind: str,
    units: float,
    unit_cost: float,
    meta: dict | None = None,
) -> None:
    conn.execute(
        "INSERT INTO spend_ledger (ts, run_id, provider, kind, units, unit_cost, cost_usd, meta) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            iso(now),
            run_id,
            provider,
            kind,
            units,
            unit_cost,
            units * unit_cost,
            json.dumps(meta) if meta else None,
        ),
    )
    conn.commit()


def record_llm(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    run_id: int | None,
    now: datetime,
    model: str,
    usage: Usage,
    provider: str = "llm",
) -> None:
    """Token rows at the per-model prices in `prices.llm`. Unknown prices are recorded at 0."""
    price = settings.prices.llm.get(model) or {}
    per_in = float(price.get("input_per_mtok", 0.0)) / 1e6
    per_out = float(price.get("output_per_mtok", 0.0)) / 1e6
    meta = {"model": model}
    record(
        conn,
        run_id=run_id,
        now=now,
        provider=provider,
        kind="tokens_in",
        units=usage.input_tokens,
        unit_cost=per_in,
        meta=meta,
    )
    record(
        conn,
        run_id=run_id,
        now=now,
        provider=provider,
        kind="tokens_out",
        units=usage.output_tokens,
        unit_cost=per_out,
        meta=meta,
    )


def month_to_date(conn: sqlite3.Connection, now: datetime) -> dict[str, float]:
    """Spend this calendar month (UTC), by provider."""
    start = iso(now.replace(day=1, hour=0, minute=0, second=0, microsecond=0))
    rows = conn.execute(
        "SELECT provider, COALESCE(SUM(cost_usd), 0) FROM spend_ledger "
        "WHERE ts >= ? GROUP BY provider",
        (start,),
    )
    out = {"x": 0.0, "xai": 0.0, "llm": 0.0}
    out.update({provider: total for provider, total in rows})
    return out
