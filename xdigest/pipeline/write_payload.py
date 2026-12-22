"""What the writer sees of a story: its posts, each with a role, and the story's limits."""

from __future__ import annotations

import json

from xdigest.pipeline.context import RunContext, SelectedStory, post_url


def max_sentences(ctx: RunContext, section: str) -> int:
    d = ctx.settings.digest
    return {"important": d.important_max_sentences, "medium": d.medium_max_sentences}.get(
        section, 1
    )


def max_reactions(ctx: RunContext, section: str) -> int:
    d = ctx.settings.digest
    return {"important": d.important_reactions, "medium": d.medium_reactions}.get(section, 0)


def story_payload(ctx: RunContext, story: SelectedStory) -> dict:
    """Lead post first (highest relevance, then earliest), then the rest in time order.

    `role` tells the writer what each post is: `source` (scored, from the reader's accounts),
    `thread` (the same author's other posts in the thread), `context` (a post someone is
    quoting or answering, possibly by an account off the list)."""
    marks = ",".join("?" * len(story.post_ids))
    rows = ctx.conn.execute(
        f"SELECT p.post_id, p.author_id, p.text, p.urls, p.refs, p.created_at, "
        f"p.conversation_id, s.relevance, COALESCE(a.handle, p.author_handle) AS handle "
        f"FROM posts p LEFT JOIN accounts a ON a.user_id = p.author_id "
        f"LEFT JOIN scores s ON s.post_id = p.post_id WHERE p.post_id IN ({marks}) "
        f"ORDER BY s.relevance IS NULL, s.relevance DESC, p.created_at, p.post_id",
        story.post_ids,
    ).fetchall()
    rows = rows[:1] + sorted(rows[1:], key=lambda r: (r["created_at"], r["post_id"]))
    sources = {r["author_id"] for r in rows if r["relevance"] is not None}
    return {
        "story_id": story.story_id,
        "story_key": story.story_key,
        "section": story.section,
        "max_sentences": max_sentences(ctx, story.section),
        "max_reactions": max_reactions(ctx, story.section),
        "primary_url": story.primary_url,
        "posts": [_post_payload(r, sources) for r in rows],
    }


def _post_payload(r, sources: set[str]) -> dict:
    role = (
        "source"
        if r["relevance"] is not None
        else "thread"
        if r["author_id"] in sources
        else "context"
    )
    out = {
        "post_id": r["post_id"],
        "role": role,
        "author": r["handle"] or "unknown",
        "posted_at": r["created_at"],
        "text": r["text"],
        "urls": json.loads(r["urls"]),
        "url": post_url(r["handle"] or "i", r["post_id"]),
    }
    for ref in json.loads(r["refs"] or "[]"):
        out["quotes" if ref["type"] == "quoted" else "replies_to"] = ref["id"]
    if r["conversation_id"] and r["conversation_id"] != r["post_id"]:
        out["in_thread"] = r["conversation_id"]
    return out
