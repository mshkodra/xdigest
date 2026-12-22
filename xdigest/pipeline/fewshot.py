"""The few-shot block in the scorer's system prompt: the owner's recent 👍 and 👎 items."""

from __future__ import annotations

import sqlite3


def block(conn: sqlite3.Connection, each: int) -> str:
    """Up to `each` most recent liked and disliked items, or '' before any feedback."""
    parts = []
    for value, heading in (
        (1, "Items the reader marked useful (👍)"),
        (-1, "Items the reader marked not useful (👎)"),
    ):
        rows = conn.execute(
            "SELECT s.title, di.body FROM feedback f "
            "JOIN digest_items di ON di.item_id = f.item_id "
            "JOIN stories s ON s.story_id = di.story_id "
            "WHERE f.value = ? ORDER BY f.created_at DESC, f.feedback_id DESC LIMIT ?",
            (value, each),
        ).fetchall()
        if rows:
            lines = [f"- {title or 'Untitled'}: {body}" for title, body in rows]
            parts.append(f"## {heading}\n\n" + "\n".join(lines))
    if not parts:
        return ""
    return "# The reader's recent feedback\n\nCalibrate to these.\n\n" + "\n\n".join(parts)
