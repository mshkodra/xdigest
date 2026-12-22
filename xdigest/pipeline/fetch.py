"""API lane: poll `core` and `probation` timelines with since_id (section 7.1).

After each account: a ledger row, then posts, `account_refs` and the since_id advance.

Two once-a-day rules, both judged by the account's ledger rows since local midnight:
- A cap below the endpoint minimum of 5 posts (degrade level 2 probation cap) cannot be sent
  as max_results, so those accounts are fetched once a day with the minimum instead.
- With `fetch.quiet_accounts_once_a_day`, an account that returned 0 posts waits for the next
  local day (section 13 fallback while zero-post billing is unconfirmed).
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

from xdigest.db import iso, kv_get, kv_set
from xdigest.errors import StepError
from xdigest.models import Post
from xdigest.pipeline.context import RunContext
from xdigest.sources.x_api import ENDPOINT_MIN_RESULTS, RateLimited

LAST_FETCH_DAY = "last_api_fetch_day"
ON_LIST = ("core", "probation", "grok")
_STATUS_URL = re.compile(
    r"^https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})/status/\d+"
)


def run(ctx: RunContext) -> None:
    today = _local_day(ctx)
    ctx.stats.update(posts_read=0, accounts_fetched=0, accounts_truncated=0)
    if ctx.degrade_level >= 5:
        ctx.stats["fetch_skipped"] = "budget level 5: no X API calls"
        return
    if ctx.degrade_level >= 4 and kv_get(ctx.conn, LAST_FETCH_DAY) == today:
        ctx.stats["fetch_skipped"] = "budget level 4: already fetched today"
        return
    accounts = ctx.conn.execute(
        "SELECT user_id, handle, tier, since_id, per_run_cap FROM accounts "
        "WHERE tier IN ('core', 'probation') ORDER BY handle"
    ).fetchall()
    if not accounts:
        raise StepError(
            "fetch",
            "the account list has no core or probation accounts",
            "run `xdigest resolve-handles handles.txt`",
        )

    on_list = {
        r[0].lower()
        for r in ctx.conn.execute(f"SELECT handle FROM accounts WHERE tier IN {ON_LIST}")
    }
    caps = tier_caps(ctx)
    midnight = _local_midnight_utc(ctx)
    cfg = ctx.settings.fetch
    for acct in accounts:
        remaining = cfg.run_post_cap - ctx.stats["posts_read"]
        if remaining < ENDPOINT_MIN_RESULTS:
            ctx.stats["fetch_stopped_at_run_cap"] = True
            break
        cap = min(caps[acct["tier"]], acct["per_run_cap"])
        last = _units_since(ctx, acct["handle"], midnight)
        if cap < ENDPOINT_MIN_RESULTS and last is not None:
            continue
        if cfg.quiet_accounts_once_a_day and last == 0:
            continue
        start = None
        if acct["since_id"] is None:
            start = ctx.now - timedelta(hours=cfg.first_fetch_lookback_hours)
        try:
            result = ctx.services.source.fetch_user_posts(
                acct["user_id"],
                since_id=acct["since_id"],
                start_time=start,
                limit=max(ENDPOINT_MIN_RESULTS, min(cap, remaining)),
            )
        except RateLimited as e:
            ctx.stats["rate_limited_until"] = e.reset
            break
        ctx.spend(
            "x",
            "post_read",
            result.billed_units,
            ctx.settings.prices.x_post_read,
            {"handle": acct["handle"]},
        )
        for post in result.posts:
            _store(ctx, post, acct["handle"], on_list)
        if result.posts:
            newest = max(result.posts, key=lambda p: int(p.post_id)).post_id
            ctx.conn.execute(
                "UPDATE accounts SET since_id = ? WHERE user_id = ?", (newest, acct["user_id"])
            )
        ctx.conn.commit()
        ctx.stats["posts_read"] += len(result.posts)
        ctx.stats["accounts_fetched"] += 1
        ctx.stats["accounts_truncated"] += int(result.truncated)
        if getattr(ctx.services.source, "rate_limit_remaining", None) == 0:
            ctx.stats["rate_limited_until"] = "window exhausted"
            break
    kv_set(ctx.conn, LAST_FETCH_DAY, today)
    ctx.conn.commit()


def tier_caps(ctx: RunContext) -> dict[str, int]:
    cfg, guard = ctx.settings.fetch, ctx.settings.budget_guard
    core, probation = cfg.core_cap, cfg.probation_cap
    if ctx.degrade_level >= 2:
        probation = min(probation, guard.level2_probation_cap)
    if ctx.degrade_level >= 3:
        core = min(core, guard.level3_core_cap)
    return {"core": core, "probation": probation}


def quoted_handle(urls: list[str]) -> str | None:
    """The quoted post's author, from its expanded URL (expansions stay off)."""
    for url in urls:
        m = _STATUS_URL.match(url)
        if m:
            return m.group(1)
    return None


def _store(ctx: RunContext, post: Post, author: str, on_list: set[str]) -> None:
    cur = ctx.conn.execute(
        "INSERT OR IGNORE INTO posts (post_id, author_id, author_handle, created_at, text, "
        "lang, conversation_id, is_quote, urls, mentions, metrics, lane, run_id, fetched_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'api', ?, ?)",
        (
            post.post_id,
            post.author_id,
            author,
            post.created_at,
            post.text,
            post.lang,
            post.conversation_id,
            int(post.is_quote),
            json.dumps(post.urls),
            json.dumps(post.mentions),
            json.dumps(post.metrics) if post.metrics else None,
            ctx.run_id,
            iso(ctx.now),
        ),
    )
    if cur.rowcount == 0:
        return  # already stored by an earlier run; its refs exist too
    refs = [(h, "mention") for h in post.mentions]
    quoted = quoted_handle(post.urls) if post.is_quote else None
    if quoted:
        refs.append((quoted, "quote"))
    for handle, kind in refs:
        if handle.lower() in on_list or handle.lower() == author.lower():
            continue
        ctx.conn.execute(
            "INSERT OR IGNORE INTO account_refs (referrer_id, target_handle, post_id, kind, "
            "created_at) VALUES (?, ?, ?, ?, ?)",
            (post.author_id, handle, post.post_id, kind, iso(ctx.now)),
        )


def _units_since(ctx: RunContext, handle: str, since: datetime) -> float | None:
    """Posts returned by this account's latest fetch since `since`, or None if not fetched."""
    row = ctx.conn.execute(
        "SELECT units FROM spend_ledger WHERE provider = 'x' AND kind = 'post_read' "
        "AND json_extract(meta, '$.handle') = ? AND ts >= ? ORDER BY entry_id DESC LIMIT 1",
        (handle, iso(since)),
    ).fetchone()
    return row[0] if row else None


def _local_day(ctx: RunContext) -> str:
    return ctx.now.astimezone(ctx.settings.tz).date().isoformat()


def _local_midnight_utc(ctx: RunContext) -> datetime:
    local = ctx.now.astimezone(ctx.settings.tz)
    return local.replace(hour=0, minute=0, second=0, microsecond=0)
