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

    delivered_posts = sum(len(s.post_ids) for s in ctx.selected)
    ctx.stats["posts_filtered"] = max(ctx.stats["posts_read"] - delivered_posts, 0)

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
