"""Group scored posts into stories and assign each to a section (section 7.4).

M0 placeholder: groups this run's posts by story_key and sections by max relevance. M2 builds
the real ranking: the 36-hour window, the author bonus, repeat suppression and breaking.
"""

from __future__ import annotations

from collections import defaultdict

from xdigest.db import iso
from xdigest.pipeline.context import RunContext, SelectedStory

TRACKED = {"core", "probation", "grok"}


def run(ctx: RunContext) -> None:
    rows = ctx.conn.execute(
        "SELECT s.post_id, s.relevance, s.story_key, s.primary_url, p.author_id, a.tier "
        "FROM scores s JOIN posts p ON p.post_id = s.post_id "
        "LEFT JOIN accounts a ON a.user_id = p.author_id WHERE p.run_id = ?",
        (ctx.run_id,),
    ).fetchall()
    groups: dict[str, list] = defaultdict(list)
    for r in rows:
        groups[r["story_key"]].append(r)

    d = ctx.settings.digest
    selected: list[SelectedStory] = []
    for key, posts in groups.items():
        top = max(p["relevance"] for p in posts)
        if top < d.low_min_relevance:
            continue
        section = (
            "important"
            if top >= d.important_min_relevance
            else "medium"
            if top >= d.medium_min_relevance
            else "low"
        )
        primary = next((p["primary_url"] for p in posts if p["primary_url"]), None)
        story_id = _upsert_story(ctx, key, primary, [p["post_id"] for p in posts])
        tracked = {p["author_id"] for p in posts if p["tier"] in TRACKED}
        selected.append(
            SelectedStory(
                story_id=story_id,
                story_key=key,
                section=section,
                score=float(top),
                primary_url=primary,
                post_ids=[p["post_id"] for p in posts],
                n_accounts=len(tracked),
                outside_list=not tracked,
            )
        )
    ctx.conn.commit()

    selected.sort(key=lambda s: (-s.score, -s.n_accounts, s.story_key))
    low = [s for s in selected if s.section == "low"][: d.low_max]
    ctx.selected = [s for s in selected if s.section != "low"] + low
    ctx.stats["stories"] = len(ctx.selected)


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
