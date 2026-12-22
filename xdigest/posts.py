"""Insert a fetched post. One place for the column list, shared by every lane."""

from __future__ import annotations

import json
import sqlite3

from xdigest.models import Post


def insert(
    conn: sqlite3.Connection,
    post: Post,
    *,
    author_handle: str | None,
    lane: str,
    run_id: int | None,
    fetched_at: str,
    author_id: str | None = None,
) -> bool:
    """INSERT OR IGNORE; True if the post is new."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO posts (post_id, author_id, author_handle, created_at, text, lang, "
        "conversation_id, is_quote, urls, mentions, metrics, refs, lane, run_id, fetched_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            post.post_id,
            author_id or post.author_id,
            author_handle,
            post.created_at,
            post.text,
            post.lang,
            post.conversation_id,
            int(post.is_quote),
            json.dumps(post.urls),
            json.dumps(post.mentions),
            json.dumps(post.metrics) if post.metrics else None,
            json.dumps(post.refs),
            lane,
            run_id,
            fetched_at,
        ),
    )
    return cur.rowcount > 0
