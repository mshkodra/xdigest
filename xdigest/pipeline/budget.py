"""Project month-end spend and set the degrade level before any fetch (section 9).

Levels are cumulative: level 3 also applies the effects of levels 1 and 2. A budget notice is
posted only when the level changes.
"""

from __future__ import annotations

import calendar
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime

from xdigest import ledger, messages
from xdigest.config import Settings
from xdigest.db import kv_get, kv_set
from xdigest.errors import XDigestError
from xdigest.pipeline.context import RunContext
from xdigest.sources.x_api import ENDPOINT_MIN_RESULTS

LEVEL_KEY = "degrade_level"
MIN_ELAPSED_DAYS = 1.0  # keeps the first hours of a month from projecting wildly


@dataclass
class Assessment:
    level: int
    mtd: dict[str, float]
    projected: dict[str, float]


def assess(conn: sqlite3.Connection, settings: Settings, now: datetime) -> Assessment:
    mtd = ledger.month_to_date(conn, now)
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    elapsed = max((now - start).total_seconds() / 86400, MIN_ELAPSED_DAYS)
    days = calendar.monthrange(now.year, now.month)[1]
    projected = {p: v / elapsed * days for p, v in mtd.items()}
    return Assessment(level_for(settings, mtd["x"], projected["x"]), mtd, projected)


def level_for(settings: Settings, mtd: float, projected: float) -> int:
    g, budget = settings.budget_guard, settings.budget_usd.x
    if mtd >= g.level5_mtd_ratio * budget:
        return 5
    if mtd > g.level4_mtd_ratio * budget:
        return 4
    if projected > g.level3_projected_ratio * budget:
        return 3
    if projected > g.level2_projected_ratio * budget:
        return 2
    if projected > g.level1_projected_ratio * budget:
        return 1
    return 0


def effect(settings: Settings, level: int) -> str:
    g = settings.budget_guard
    probation = (
        "probation accounts fetched once a day"
        if g.level2_probation_cap < ENDPOINT_MIN_RESULTS
        else f"probation accounts capped at {g.level2_probation_cap} posts per run"
    )
    return [
        "normal",
        "skip thread fetch",
        f"skip thread fetch, {probation}",
        f"skip thread fetch, {probation}, core accounts capped at {g.level3_core_cap} posts "
        "per run",
        "X API fetched once a day",
        "no X API calls; digest from the search lane only",
    ][level]


def run(ctx: RunContext) -> None:
    a = assess(ctx.conn, ctx.settings, ctx.now)
    ctx.degrade_level = a.level
    ctx.stats["budget"] = {
        "level": a.level,
        "x_mtd": round(a.mtd["x"], 4),
        "x_projected": round(a.projected["x"], 4),
    }
    previous = int(kv_get(ctx.conn, LEVEL_KEY) or 0)
    kv_set(ctx.conn, LEVEL_KEY, str(a.level))
    ctx.conn.commit()
    if a.level == previous:
        return
    notice = messages.budget_notice(
        a.projected["x"], ctx.settings.budget_usd.x, a.level, effect(ctx.settings, a.level)
    )
    try:
        ctx.services.notifier.send_text(notice.text, silent=notice.silent)
    except XDigestError as e:  # a lost notice must not stop the run; the level is applied
        print(f"Budget notice not posted ({e}): {notice.text}", file=sys.stderr)
