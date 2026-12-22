"""Read Discord reactions and commands and apply them (section 7.8).

Reactions are read as state, not events: each run compares the current 👍/👎 on recent items
(and ✅/❌ on pending proposals) with what is stored, so a removed reaction removes the row.
Commands are applied exactly once: the `commands` table is written in the same transaction as
the command's effect, before the reply is posted; a reply that failed to post is resent.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta

from xdigest.db import iso, kv_get, kv_set
from xdigest.models import Command, Reaction
from xdigest.pipeline import owner_commands, review
from xdigest.pipeline.context import RunContext

DISCORD_CURSOR = "discord_last_message_id"


def run(ctx: RunContext) -> None:
    notifier = ctx.services.notifier
    since = iso(ctx.now - timedelta(days=ctx.settings.discord.feedback_window_days))
    items = dict(
        ctx.conn.execute(
            "SELECT di.message_id, di.item_id FROM digest_items di "
            "JOIN digests d ON d.digest_id = di.digest_id WHERE di.message_id IS NOT NULL "
            "AND di.section IN ('important', 'medium') AND d.sent_at >= ?",
            (since,),
        ).fetchall()
    )
    proposals = dict(
        ctx.conn.execute(
            "SELECT message_id, proposal_id FROM review_proposals "
            "WHERE status = 'pending' AND message_id IS NOT NULL"
        ).fetchall()
    )
    updates = notifier.drain_updates(
        since_message_id=kv_get(ctx.conn, DISCORD_CURSOR),
        watch_message_ids=[*items, *proposals],
    )
    state: dict[str, dict[str, bool]] = defaultdict(dict)
    for u in updates:
        if isinstance(u, Reaction):
            state[u.message_id][u.emoji] = u.present
    ctx.stats["feedback_changed"] = sum(
        _feedback(ctx, items[mid], s) for mid, s in state.items() if mid in items
    )
    for mid, s in state.items():
        if mid in proposals:
            _proposal(ctx, proposals[mid], s)
    ctx.stats.update(commands_applied=0, commands_ignored=0)
    for (mid,) in ctx.conn.execute(
        "SELECT message_id FROM commands WHERE status = 'applied' AND reply_id IS NULL "
        "ORDER BY CAST(message_id AS INTEGER)"
    ).fetchall():
        _command(ctx, Command(mid, "", "", ""))  # replies that failed to post last time
    for c in sorted(
        (u for u in updates if isinstance(u, Command)), key=lambda c: int(c.message_id)
    ):
        _command(ctx, c)
    ctx.conn.commit()


def _feedback(ctx: RunContext, item_id: int, s: dict[str, bool]) -> bool:
    up, down = s.get("👍", False), s.get("👎", False)
    before = ctx.conn.execute("SELECT value FROM feedback WHERE item_id = ?", (item_id,)).fetchone()
    if up == down:  # both or neither: no opinion
        ctx.conn.execute("DELETE FROM feedback WHERE item_id = ?", (item_id,))
        return before is not None
    value = 1 if up else -1
    if before and before[0] == value:
        return False
    ctx.conn.execute(
        "INSERT INTO feedback (item_id, value, created_at) VALUES (?, ?, ?) "
        "ON CONFLICT(item_id) DO UPDATE SET value = excluded.value, "
        "created_at = excluded.created_at",
        (item_id, value, iso(ctx.now)),
    )
    return True


def _proposal(ctx: RunContext, proposal_id: int, s: dict[str, bool]) -> None:
    yes, no = s.get("✅", False), s.get("❌", False)
    if yes != no:
        review.decide(ctx, proposal_id, approved=yes)


def _command(ctx: RunContext, c: Command) -> None:
    notifier = ctx.services.notifier
    seen = ctx.conn.execute(
        "SELECT status, reply, reply_id FROM commands WHERE message_id = ?", (c.message_id,)
    ).fetchone()
    if seen is None:
        text = c.text.strip()
        if c.author_id != str(notifier.owner_id) or not text.startswith("!"):
            ctx.conn.execute(
                "INSERT INTO commands (message_id, author_id, text, sent_at, status, handled_at) "
                "VALUES (?, ?, ?, ?, 'ignored', ?)",
                (c.message_id, c.author_id, text[:200], c.sent_at, iso(ctx.now)),
            )
            ctx.stats["commands_ignored"] += 1
            _advance(ctx, c.message_id)
            return
        reply = owner_commands.apply(ctx, text, _sent_at(c, ctx))
        ctx.conn.execute(
            "INSERT INTO commands (message_id, author_id, text, sent_at, status, reply, "
            "handled_at) VALUES (?, ?, ?, ?, 'applied', ?, ?)",
            (c.message_id, c.author_id, text, c.sent_at, reply.text, iso(ctx.now)),
        )
        _advance(ctx, c.message_id)  # commits the effect and the record together
        ctx.stats["commands_applied"] += 1
        seen = ("applied", reply.text, None)
    if seen[0] == "applied" and seen[2] is None:
        reply_id = notifier.send_text(seen[1], silent=True)
        notifier.react(c.message_id, "✅")
        ctx.conn.execute(
            "UPDATE commands SET reply_id = ? WHERE message_id = ?", (reply_id, c.message_id)
        )
    _advance(ctx, c.message_id)


def _advance(ctx: RunContext, message_id: str) -> None:
    current = kv_get(ctx.conn, DISCORD_CURSOR)
    if current is None or int(message_id) > int(current):
        kv_set(ctx.conn, DISCORD_CURSOR, message_id)
    ctx.conn.commit()


def _sent_at(c: Command, ctx: RunContext) -> datetime:
    try:
        return datetime.fromisoformat(c.sent_at).astimezone(ctx.settings.tz)
    except ValueError:
        return ctx.now.astimezone(ctx.settings.tz)
