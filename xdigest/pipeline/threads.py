"""Context for selected stories (section 7.5): marked threads and the posts being answered.

1. Marked threads: when an Important story's lead post heads a thread the author marked as one
   (🧵, "thread", "1/", 👇), fetch the author's posts in it. At most `threads.max_threads`.
2. Context posts: for Important and Medium stories, fetch the head of any conversation a post
   sits in and any post it quotes or replies to, so commentary is written up as commentary.
   One batched lookup per level, two levels (a head often quotes the article being discussed),
   at most `threads.max_context_posts` per run.

Fetched posts are stored with lane 'thread' (context: never scored) and joined to the story.
Skipped at budget level 1 or higher.
"""

from __future__ import annotations

import json
import re

from xdigest import posts
from xdigest.db import iso
from xdigest.pipeline.context import RunContext, SelectedStory, post_url
from xdigest.sources.x_api import RateLimited

_MARKER = re.compile(r"🧵|👇|\bthread\b|(?:^|\s|\()1/", re.I)
_STATUS = re.compile(r"/status/(\d+)")
LEVELS = 2


def run(ctx: RunContext) -> None:
    ctx.stats.update(threads_fetched=0, context_posts=0)
    if ctx.degrade_level >= 1:
        ctx.stats["threads_skipped"] = f"budget level {ctx.degrade_level}"
        return
    try:
        _marked_threads(ctx)
        _context(ctx)
    except RateLimited:
        ctx.stats["threads_rate_limited"] = True


def _marked_threads(ctx: RunContext) -> None:
    cfg = ctx.settings.threads
    for story in [s for s in ctx.selected if s.section == "important"]:
        if ctx.stats["threads_fetched"] >= cfg.max_threads:
            break
        lead = _lead(ctx, story.post_ids)
        if lead is None or lead["conversation_id"] != lead["post_id"]:
            continue
        if not _MARKER.search(lead["text"]):
            continue
        result = ctx.services.source.fetch_thread(
            lead["conversation_id"], lead["handle"], limit=cfg.max_posts_per_thread
        )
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
            posts.insert(
                ctx.conn,
                p,
                author_handle=lead["handle"],
                lane="thread",
                run_id=ctx.run_id,
                fetched_at=iso(ctx.now),
                author_id=lead["author_id"],
            )
            added.append(p.post_id)
        _attach(ctx, story, added)
        story.thread_link = post_url(lead["handle"], lead["post_id"])
        ctx.stats["threads_fetched"] += 1


def _context(ctx: RunContext) -> None:
    budget = ctx.settings.threads.max_context_posts
    stories = [s for s in ctx.selected if s.section in ("important", "medium")]
    for _ in range(LEVELS):
        wanted: dict[str, list[SelectedStory]] = {}
        for story in stories:
            for pid in _missing_refs(ctx, story.post_ids):
                wanted.setdefault(pid, []).append(story)
        ids = list(wanted)[: budget - ctx.stats["context_posts"]]
        if not ids:
            return
        result = ctx.services.source.fetch_posts(ids)
        p = ctx.settings.prices
        ctx.spend("x", "post_read", result.billed_units, p.x_post_read, {"context": len(ids)})
        if result.authors:
            ctx.spend("x", "user_read", len(result.authors), p.x_user_read, {"context": True})
        for post in result.posts:
            posts.insert(
                ctx.conn,
                post,
                author_handle=result.authors.get(post.author_id),
                lane="thread",
                run_id=ctx.run_id,
                fetched_at=iso(ctx.now),
            )
            for story in wanted.get(post.post_id, []):
                _attach(ctx, story, [post.post_id])
        ctx.stats["context_posts"] += len(result.posts)
        missing = set(ids) - {post.post_id for post in result.posts}
        for pid in missing:  # deleted or protected: remember, so it is not asked for again
            ctx.conn.execute(
                "INSERT OR IGNORE INTO kv (key, value) VALUES (?, 'missing')",
                (f"post_unavailable:{pid}",),
            )
        ctx.conn.commit()


def _missing_refs(ctx: RunContext, post_ids: list[str]) -> list[str]:
    """Conversation heads and quoted / replied-to posts of `post_ids` not stored yet."""
    marks = ",".join("?" * len(post_ids))
    out: list[str] = []
    for row in ctx.conn.execute(
        f"SELECT post_id, conversation_id, is_quote, urls, refs FROM posts "
        f"WHERE post_id IN ({marks})",
        post_ids,
    ):
        ids = [r["id"] for r in json.loads(row["refs"] or "[]")]
        if row["is_quote"] and not ids:  # stored before refs were kept: read the quoted URL
            ids = [m for u in json.loads(row["urls"]) for m in _STATUS.findall(u)][:1]
        if row["conversation_id"] and row["conversation_id"] != row["post_id"]:
            ids.append(row["conversation_id"])
        out += [i for i in ids if i not in out and i not in post_ids]
    if not out:
        return []
    marks = ",".join("?" * len(out))
    have = {
        r[0] for r in ctx.conn.execute(f"SELECT post_id FROM posts WHERE post_id IN ({marks})", out)
    }
    gone = {
        r[0].split(":", 1)[1]
        for r in ctx.conn.execute(
            f"SELECT key FROM kv WHERE key IN ({marks})", [f"post_unavailable:{i}" for i in out]
        )
    }
    return [i for i in out if i not in have and i not in gone]


def _attach(ctx: RunContext, story: SelectedStory, post_ids: list[str]) -> None:
    ctx.conn.executemany(
        "INSERT OR IGNORE INTO story_posts (story_id, post_id) VALUES (?, ?)",
        [(story.story_id, pid) for pid in post_ids],
    )
    ctx.conn.commit()
    story.post_ids = sorted(set(story.post_ids) | set(post_ids), key=int)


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
