"""Fetch full threads for Important stories (section 7.5).

Only when the story's lead post is the head of a thread the author marked as one (🧵, "thread",
"1/", 👇): searching every Important story would cost a call each. At most `threads.max_threads`
threads per run, `threads.max_posts_per_thread` posts each. Skipped at budget level 1 or higher.
"""

from __future__ import annotations

import json
import re

from xdigest.db import iso
from xdigest.pipeline.context import RunContext, post_url
from xdigest.sources.x_api import RateLimited

_MARKER = re.compile(r"🧵|👇|\bthread\b|(?:^|\s|\()1/", re.I)


def run(ctx: RunContext) -> None:
    ctx.stats["threads_fetched"] = 0
    if ctx.degrade_level >= 1:
        ctx.stats["threads_skipped"] = f"budget level {ctx.degrade_level}"
        return
    cfg = ctx.settings.threads
    for story in [s for s in ctx.selected if s.section == "important"]:
        if ctx.stats["threads_fetched"] >= cfg.max_threads:
            break
        lead = _lead(ctx, story.post_ids)
        if lead is None or lead["conversation_id"] != lead["post_id"]:
            continue
        if not _MARKER.search(lead["text"]):
            continue
        try:
            result = ctx.services.source.fetch_thread(
                lead["conversation_id"], lead["handle"], limit=cfg.max_posts_per_thread
            )
        except RateLimited:
            ctx.stats["threads_rate_limited"] = True
            break
        ctx.spend(
            "x",
            "post_read",
            result.billed_units,
            ctx.settings.prices.x_post_read,
            {"handle": lead["handle"], "thread": lead["post_id"]},
        )
        added = []
        for p in result.posts:
            if p.post_id == lead["post_id"]:
                continue
            ctx.conn.execute(
                "INSERT OR IGNORE INTO posts (post_id, author_id, author_handle, created_at, "
                "text, lang, conversation_id, is_quote, urls, mentions, metrics, lane, run_id, "
                "fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'thread', ?, ?)",
                (
                    p.post_id,
                    lead["author_id"],
                    lead["handle"],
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
            ctx.conn.execute(
                "INSERT OR IGNORE INTO story_posts (story_id, post_id) VALUES (?, ?)",
                (story.story_id, p.post_id),
            )
            added.append(p.post_id)
        ctx.conn.commit()
        story.post_ids = sorted(set(story.post_ids) | set(added), key=int)
        story.thread_link = post_url(lead["handle"], lead["post_id"])
        ctx.stats["threads_fetched"] += 1


def _lead(ctx: RunContext, post_ids: list[str]):
    """The story's highest-relevance post from the API lane, earliest first on ties."""
    marks = ",".join("?" * len(post_ids))
    return ctx.conn.execute(
        f"SELECT p.post_id, p.text, p.conversation_id, p.author_id, a.handle FROM posts p "
        f"JOIN scores s ON s.post_id = p.post_id JOIN accounts a ON a.user_id = p.author_id "
        f"WHERE p.post_id IN ({marks}) AND p.lane = 'api' "
        f"ORDER BY s.relevance DESC, p.created_at ASC LIMIT 1",
        post_ids,
    ).fetchone()
