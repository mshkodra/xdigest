"""API lane: poll `core` and `probation` timelines with since_id (section 7.1).

M0 scope: caps, the per-run post cap, since_id advance and one ledger row per account.
M1 adds the real client, `account_refs`, long-form text and degrade-level caps.
"""

from __future__ import annotations

import json
from datetime import timedelta

from xdigest.db import iso
from xdigest.errors import StepError
from xdigest.pipeline.context import RunContext

ENDPOINT_MIN_RESULTS = 5  # GET /2/users/{id}/tweets rejects max_results below 5


def run(ctx: RunContext) -> None:
    cfg = ctx.settings.fetch
    caps = {"core": cfg.core_cap, "probation": cfg.probation_cap}
    accounts = ctx.conn.execute(
        "SELECT user_id, handle, tier, since_id FROM accounts "
        "WHERE tier IN ('core', 'probation') ORDER BY handle"
    ).fetchall()
    if not accounts:
        raise StepError(
            "fetch",
            "the account list has no core or probation accounts",
            "run `xdigest resolve-handles handles.txt`",
        )
    total = truncated = 0
    for acct in accounts:
        remaining = cfg.run_post_cap - total
        if remaining < ENDPOINT_MIN_RESULTS:
            ctx.stats["fetch_stopped_at_run_cap"] = True
            break
        limit = max(ENDPOINT_MIN_RESULTS, min(caps[acct["tier"]], remaining))
        start = None
        if acct["since_id"] is None:
            start = ctx.now - timedelta(hours=cfg.first_fetch_lookback_hours)
        result = ctx.services.source.fetch_user_posts(
            acct["user_id"], since_id=acct["since_id"], start_time=start, limit=limit
        )
        ctx.spend(
            "x",
            "post_read",
            result.billed_units,
            ctx.settings.prices.x_post_read,
            {"handle": acct["handle"]},
        )
        for p in result.posts:
            ctx.conn.execute(
                "INSERT OR IGNORE INTO posts (post_id, author_id, created_at, text, lang, "
                "conversation_id, is_quote, urls, mentions, metrics, lane, run_id, fetched_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'api', ?, ?)",
                (
                    p.post_id,
                    p.author_id,
                    p.created_at,
                    p.text,
                    p.lang,
                    p.conversation_id,
                    int(p.is_quote),
                    json.dumps(p.urls),
                    json.dumps(p.mentions),
                    json.dumps(p.metrics) if p.metrics else None,
                    ctx.run_id,
                    iso(ctx.now),
                ),
            )
        if result.posts:
            newest = max(result.posts, key=lambda p: int(p.post_id)).post_id
            ctx.conn.execute(
                "UPDATE accounts SET since_id = ? WHERE user_id = ?", (newest, acct["user_id"])
            )
        ctx.conn.commit()
        total += len(result.posts)
        truncated += int(result.truncated)
    ctx.stats["posts_read"] = total
    ctx.stats["accounts_truncated"] = truncated
