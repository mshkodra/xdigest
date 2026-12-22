"""Group scored posts into stories, rank them and assign sections (section 7.4).

1. Posts created in the last `rank.window_hours`, grouped into stories: same story_key, the
   same author's thread, or a post quoting or replying to another post in the window (or to
   the post another story's key points at). A release and the reactions to it are one story.
2. Story score = max(relevance) + author_bonus * ln(distinct authors).
3. Eligible at max relevance >= digest.low_min_relevance, unless delivered in the last
   `rank.repeat_window_days` without its distinct authors having at least doubled since.
4. Section by max relevance. `rank.breaking_authors` distinct tracked authors posting in this
   run make a story breaking: Important whatever its relevance.
5. Important and Medium are uncapped; Low keeps its top `digest.low_max` by story score.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import timedelta

from xdigest.db import iso
from xdigest.pipeline.context import RunContext, SelectedStory
from xdigest.storykey import x_post_id

TRACKED = ("core", "probation", "grok")
ORDER = {"important": 0, "medium": 1, "low": 2}


def run(ctx: RunContext) -> None:
    since = iso(ctx.now - timedelta(hours=ctx.settings.rank.window_hours))
    rows = ctx.conn.execute(
        "SELECT s.post_id, s.relevance, s.story_key, s.primary_url, p.author_id, p.run_id, "
        "p.conversation_id, p.refs, "
        "a.tier FROM scores s JOIN posts p ON p.post_id = s.post_id "
        "LEFT JOIN accounts a ON a.user_id = p.author_id WHERE p.created_at >= ?",
        (since,),
    ).fetchall()
    keys = _group_keys(ctx, rows)
    groups: dict[str, list] = defaultdict(list)
    for r in rows:
        groups[keys.get(r["post_id"], r["story_key"])].append(r)

    d, rank = ctx.settings.digest, ctx.settings.rank
    candidates: list[SelectedStory] = []
    suppressed = 0
    for key, posts in groups.items():
        top = max(p["relevance"] for p in posts)
        if top < d.low_min_relevance:
            continue
        authors = {p["author_id"] for p in posts}
        tracked = {p["author_id"] for p in posts if p["tier"] in TRACKED}
        tracked_this_run = {
            p["author_id"] for p in posts if p["tier"] in TRACKED and p["run_id"] == ctx.run_id
        }
        primary = next((p["primary_url"] for p in posts if p["primary_url"]), None)
        story_id = _upsert_story(ctx, key, primary, [p["post_id"] for p in posts])
        if _recently_delivered(ctx, story_id, len(authors)):
            suppressed += 1
            continue
        breaking = len(tracked_this_run) >= rank.breaking_authors
        candidates.append(
            SelectedStory(
                story_id=story_id,
                story_key=key,
                section="important" if breaking else section_for(ctx, top),
                score=top + rank.author_bonus * math.log(len(authors)),
                primary_url=primary,
                post_ids=sorted(p["post_id"] for p in posts),
                n_accounts=len(tracked),
                outside_list=not tracked,
                breaking=breaking,
            )
        )
    ctx.conn.commit()

    candidates.sort(key=lambda s: (ORDER[s.section], -s.score, s.story_key))
    low = [s for s in candidates if s.section == "low"]
    ctx.selected = [s for s in candidates if s.section != "low"] + low[: d.low_max]
    ctx.stats.update(
        stories=len(ctx.selected),
        repeat_suppressed=suppressed,
        low_cut=max(len(low) - d.low_max, 0),
    )


def section_for(ctx: RunContext, relevance: int) -> str:
    d = ctx.settings.digest
    if relevance >= d.important_min_relevance:
        return "important"
    if relevance >= d.medium_min_relevance:
        return "medium"
    return "low"


def _recently_delivered(ctx: RunContext, story_id: int, authors_now: int) -> bool:
    """In a digest within the repeat window, and authors have not doubled since then."""
    since = iso(ctx.now - timedelta(days=ctx.settings.rank.repeat_window_days))
    last = ctx.conn.execute(
        "SELECT MAX(d.sent_at) FROM digest_items di JOIN digests d ON d.digest_id = di.digest_id "
        "WHERE di.story_id = ? AND d.sent_at >= ?",
        (story_id, since),
    ).fetchone()[0]
    if last is None:
        return False
    authors_then = ctx.conn.execute(
        "SELECT COUNT(DISTINCT p.author_id) FROM story_posts sp JOIN posts p ON p.post_id = "
        "sp.post_id WHERE sp.story_id = ? AND p.fetched_at <= ?",
        (story_id, last),
    ).fetchone()[0]
    return authors_now < 2 * max(authors_then, 1)


def _upsert_story(ctx: RunContext, key: str, primary: str | None, post_ids: list[str]) -> int:
    now = iso(ctx.now)
    ctx.conn.execute(
        "INSERT INTO stories (story_key, primary_url, first_seen_at, last_seen_at) "
        "VALUES (?, ?, ?, ?) ON CONFLICT(story_key) DO UPDATE SET "
        "last_seen_at = excluded.last_seen_at, "
        "primary_url = COALESCE(stories.primary_url, excluded.primary_url)",
        (key, primary, now, now),
    )
    story_id = ctx.conn.execute(
        "SELECT story_id FROM stories WHERE story_key = ?", (key,)
    ).fetchone()[0]
    ctx.conn.executemany(
        "INSERT OR IGNORE INTO story_posts (story_id, post_id) VALUES (?, ?)",
        [(story_id, pid) for pid in post_ids],
    )
    return story_id


def _group_keys(ctx: RunContext, rows) -> dict[str, str]:
    """post_id -> the key of its story, for posts whose story spans more than one key.

    Union-find over posts. The group's key is the best one: a link outside X, then a link to
    an X post, then a topic slug, higher relevance first within a kind. Written back to
    `scores` so later runs group the same way."""
    by_id = {r["post_id"]: r for r in rows}
    parent = {pid: pid for pid in by_id}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        parent[find(a)] = find(b)

    first: dict[tuple, str] = {}
    for r in rows:
        targets = [ref["id"] for ref in json.loads(r["refs"] or "[]")]
        pointed = x_post_id(r["story_key"])
        if pointed:
            targets.append(pointed)
        if r["conversation_id"] and r["conversation_id"] != r["post_id"]:
            targets.append(r["conversation_id"])
        for link in [
            ("key", r["story_key"]),
            ("thread", r["author_id"], r["conversation_id"]),
            *[("post", t) for t in targets],
        ]:
            if link[-1] is None:
                continue
            if link[0] == "post" and link[1] in by_id:
                union(r["post_id"], link[1])
            first.setdefault(link, r["post_id"])
            union(r["post_id"], first[link])

    groups: dict[str, list] = defaultdict(list)
    for r in rows:
        groups[find(r["post_id"])].append(r)
    out: dict[str, str] = {}
    for posts in groups.values():
        if len({p["story_key"] for p in posts}) < 2:
            continue
        best = max(posts, key=lambda p: (_kind(p["story_key"]), p["relevance"]))
        for p in posts:
            out[p["post_id"]] = best["story_key"]
            ctx.conn.execute(
                "UPDATE scores SET story_key = ? WHERE post_id = ?",
                (best["story_key"], p["post_id"]),
            )
    return out


def _kind(key: str) -> int:
    if key.startswith("topic:"):
        return 0
    return 1 if x_post_id(key) else 2
