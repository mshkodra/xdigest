"""Search lane (section 7.2): handle sweeps for `grok`-tier accounts plus discovery sweeps.

Items arrive already filtered by the citation rule (`sources/grok.py`). They are stored as
`posts` with lane 'grok' and scored like any other post. Discovery results by tracked authors
are discarded; the rest can reach the digest marked outside your list. The sweep is optional:
without XAI_API_KEY, or with the xAI budget spent, it is skipped and the run goes on.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, timedelta

from xdigest import ledger
from xdigest.db import iso, kv_get, kv_set, parse_iso
from xdigest.errors import ConfigError
from xdigest.models import SweepResult
from xdigest.pipeline import budget
from xdigest.pipeline.context import RunContext

DISCOVERY_KEY = "discovery_sweeps"  # JSON {"day": "YYYY-MM-DD", "count": n}, local day
DISCOVERY_ASK = (
    "Find the most significant posts in the date range for the reader's "
    "interests, from any account."
)
_URL = re.compile(r"https?://\S+")
_X = re.compile(r"^https?://(?:www\.)?(?:x|twitter)\.com/", re.I)


def run(ctx: RunContext) -> None:
    ctx.stats.update(sweep_items=0, sweep_discarded_tracked=0)
    reason = _skip_reason(ctx)
    if reason:
        ctx.stats["sweep_skipped"] = reason
        return
    cfg = ctx.settings.sweep
    until = ctx.now.date()
    since = until - timedelta(days=cfg.lookback_days)
    grok = [
        r[0]
        for r in ctx.conn.execute("SELECT handle FROM accounts WHERE tier = 'grok' ORDER BY handle")
    ]
    try:
        for i in range(0, len(grok), cfg.handles_per_call):
            batch = grok[i : i + cfg.handles_per_call]
            _store(
                ctx,
                ctx.services.sweep.sweep_handles(batch, since=since, until=until),
                "handles",
                discovery=False,
            )
        if _discovery_due(ctx):
            result = ctx.services.sweep.sweep_topic(DISCOVERY_ASK, since=since, until=until)
            _store(ctx, result, "discovery", discovery=True)
            _count_discovery(ctx)
    except ConfigError as e:  # XAI_API_KEY absent: the lane is optional
        ctx.stats["sweep_skipped"] = e.cause


def _skip_reason(ctx: RunContext) -> str | None:
    if not ctx.settings.models.sweep:
        return "XAI_MODEL is not set"
    a = budget.assess(ctx.conn, ctx.settings, ctx.now)
    cap = ctx.settings.budget_usd.xai
    if a.mtd["xai"] >= cap:
        return f"xAI spend {a.mtd['xai']:.2f} reached its {cap:g} USD budget"
    if a.projected["xai"] > cap:
        return f"xAI spend projected at {a.projected['xai']:.2f} of {cap:g} USD"
    return None


def _discovery_due(ctx: RunContext) -> bool:
    state = json.loads(kv_get(ctx.conn, DISCOVERY_KEY) or "{}")
    today = ctx.now.astimezone(ctx.settings.tz).date().isoformat()
    done = state.get("count", 0) if state.get("day") == today else 0
    return done < ctx.settings.sweep.discovery_per_day


def _count_discovery(ctx: RunContext) -> None:
    state = json.loads(kv_get(ctx.conn, DISCOVERY_KEY) or "{}")
    today = ctx.now.astimezone(ctx.settings.tz).date().isoformat()
    count = state.get("count", 0) + 1 if state.get("day") == today else 1
    kv_set(ctx.conn, DISCOVERY_KEY, json.dumps({"day": today, "count": count}))
    ctx.conn.commit()


def _store(ctx: RunContext, result: SweepResult, kind: str, *, discovery: bool) -> None:
    u, p = result.usage, ctx.settings.prices
    model = ctx.settings.models.sweep
    ledger.record_llm(
        ctx.conn, ctx.settings, run_id=ctx.run_id, now=ctx.now, model=model, usage=u, provider="xai"
    )
    meta = {"sweep": kind, "x_search_calls": u.tool_calls}
    ctx.spend("xai", "x_posts_fetched", u.x_posts_fetched, p.xai_post_fetched, meta)
    if u.x_users_fetched:
        ctx.spend("xai", "x_users_fetched", u.x_users_fetched, p.xai_user_fetched, meta)
    accounts = {
        h.lower(): (uid, tier)
        for uid, h, tier in ctx.conn.execute("SELECT user_id, handle, tier FROM accounts")
    }
    for item in result.items:
        post_id = item.post_url.rsplit("/", 1)[-1]
        acct = accounts.get(item.author_handle.lower())
        if discovery and acct and acct[1] != "bench":
            ctx.stats["sweep_discarded_tracked"] += 1
            continue
        author_id = acct[0] if acct else f"h:{item.author_handle.lower()}"
        urls = [x.rstrip(").,") for x in _URL.findall(item.summary) if not _X.match(x)]
        cur = ctx.conn.execute(
            "INSERT OR IGNORE INTO posts (post_id, author_id, author_handle, created_at, text, "
            "urls, lane, run_id, fetched_at) VALUES (?, ?, ?, ?, ?, ?, 'grok', ?, ?)",
            (
                post_id,
                author_id,
                item.author_handle,
                _created(ctx, item.created_at),
                item.summary,
                json.dumps(urls),
                ctx.run_id,
                iso(ctx.now),
            ),
        )
        ctx.stats["sweep_items"] += cur.rowcount
    ctx.conn.commit()


def _created(ctx: RunContext, value: str | None) -> str:
    """The model's timestamp if it parses and is not in the future; else the fetch time."""
    try:
        when = parse_iso(value) if value else None
    except ValueError:
        when = None
    if when and when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return iso(when) if when and when <= ctx.now else iso(ctx.now)
