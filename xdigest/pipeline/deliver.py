"""Post the digest: header, Important, Medium, the Low list, footer (section 7.7)."""

from __future__ import annotations

from xdigest import ledger, messages
from xdigest.db import iso
from xdigest.models import Digest, DigestEntry
from xdigest.pipeline.context import RunContext
from xdigest.schedule import next_run

SECTIONS = ("important", "medium", "low")


def run(ctx: RunContext) -> None:
    digest = build(ctx)
    receipt = ctx.services.notifier.send_digest(digest)
    if not ctx.services.records_delivery:
        # A preview must not count as delivered, or repeat suppression would hide these stories.
        ctx.stats["delivered"] = len(ctx.written)
        return
    cur = ctx.conn.execute(
        "INSERT INTO digests (run_id, sent_at, header_message_id, posts_read, posts_filtered) "
        "VALUES (?, ?, ?, ?, ?)",
        (
            ctx.run_id,
            iso(ctx.now),
            receipt.header_id,
            ctx.stats["posts_read"],
            ctx.stats.get("posts_filtered", 0),
        ),
    )
    digest_id = cur.lastrowid
    for rank, item in enumerate(ctx.written, start=1):
        ctx.conn.execute(
            "INSERT INTO digest_items (digest_id, story_id, section, rank, score, outside_list, "
            "message_id, body) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                digest_id,
                item.story_id,
                item.section,
                rank,
                item.score,
                int(item.outside_list),
                receipt.item_ids.get(item.story_id),
                item.body,
            ),
        )
        ctx.conn.execute(  # the few-shot block shows liked items by title
            "UPDATE stories SET title = ? WHERE story_id = ?", (item.title, item.story_id)
        )
    ctx.conn.commit()
    ctx.stats["delivered"] = len(ctx.written)


def build(ctx: RunContext) -> Digest:
    """Order items by section then score, and build every message through `messages`."""
    order = {s: i for i, s in enumerate(SECTIONS)}
    ctx.written.sort(key=lambda it: (order[it.section], -it.score))
    by_section = {s: [it for it in ctx.written if it.section == s] for s in SECTIONS}

    entries = [
        DigestEntry(it.story_id, "important", messages.important_item(it))
        for it in by_section["important"]
    ]
    entries += [
        DigestEntry(it.story_id, "medium", [messages.medium_item(it)])
        for it in by_section["medium"]
    ]
    low = messages.low_list(by_section["low"])
    if not ctx.written:
        low = [messages.nothing_above_bar()]

    ctx.stats["posts_filtered"] = _filtered(ctx)

    spend = sum(ledger.month_to_date(ctx.conn, ctx.now).values())
    local_now = ctx.now.astimezone(ctx.settings.tz)
    return Digest(
        header=messages.header(local_now, *(len(by_section[s]) for s in SECTIONS)),
        items=entries,
        low=low,
        footer=messages.footer(
            ctx.stats["posts_read"],
            ctx.stats["posts_filtered"],
            next_run(ctx.now, ctx.settings),
            spend,
            ctx.settings.budget_usd.total,
        ),
    )


def _filtered(ctx: RunContext) -> int:
    """Posts fetched by this run's API lane that are in no story of this digest."""
    delivered = {pid for s in ctx.selected for pid in s.post_ids}
    fetched = [
        r[0]
        for r in ctx.conn.execute(
            "SELECT post_id FROM posts WHERE run_id = ? AND lane = 'api'", (ctx.run_id,)
        )
    ]
    return sum(pid not in delivered for pid in fetched)
