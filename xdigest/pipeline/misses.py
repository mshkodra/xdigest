"""`!missed <url>`: why a post or link was not in a digest (section 7.8). One post read at most.

Diagnoses: author_not_tracked (becomes a candidate), scored_low (becomes a few-shot example the
scorer should have rated higher), cut_by_cap (eligible but cut by the Low cap, the ranking
window or repeat suppression), not_fetched (tracked author, post never read), unknown.
"""

from __future__ import annotations

import re

from xdigest import candidates
from xdigest.db import iso, parse_iso
from xdigest.pipeline.context import RunContext
from xdigest.storykey import key_for_url, normalize_url

_POST = re.compile(r"^https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/(\w+)/status/(\d+)")


def diagnose(ctx: RunContext, url: str) -> tuple[str, list[str]]:
    url = url.strip("<>")
    if not url.startswith(("http://", "https://")):
        return "Not checked: give the post or article URL, as in !missed https://x.com/...", []
    m = _POST.match(url)
    diagnosis, post_id, result, body = _for_post(ctx, m.group(2)) if m else _for_link(ctx, url)
    ctx.conn.execute(
        "INSERT INTO misses (url, reported_at, diagnosis, post_id, notes) VALUES (?, ?, ?, ?, ?)",
        (url, iso(ctx.now), diagnosis, post_id, result),
    )
    return result, body


def _for_post(ctx: RunContext, post_id: str):
    row = ctx.conn.execute(
        "SELECT p.post_id, p.author_id, p.conversation_id, p.fetched_at, a.handle, a.tier "
        "FROM posts p LEFT JOIN accounts a ON a.user_id = p.author_id WHERE p.post_id = ?",
        (post_id,),
    ).fetchone()
    if row is None:
        return _lookup(ctx, post_id)
    score = ctx.conn.execute(
        "SELECT relevance, story_key FROM scores WHERE post_id = ?", (post_id,)
    ).fetchone()
    if score is None:
        return (
            "not_fetched",
            post_id,
            "Missed because it was fetched but not scored yet.",
            ["It will be scored in the next run."],
        )
    rel, key = score
    bar = ctx.settings.digest.low_min_relevance
    if rel < bar:
        return (
            "scored_low",
            post_id,
            f"Missed because it scored {rel:g} of 10, below the Low bar of {bar}.",
            ["The scorer now gets it as an example of what to rate higher."],
        )
    sent = _delivered(ctx, key)
    if sent:
        return (None, post_id, f"Not missed: it was in the {sent} digest.", [])
    after = ctx.conn.execute(
        "SELECT COUNT(*) FROM digests WHERE sent_at >= ?", (row["fetched_at"],)
    ).fetchone()[0]
    if not after:
        return (
            None,
            post_id,
            f"Not missed yet: it scored {rel:g} and no digest has been posted since it was read.",
            ["It is eligible for the next one."],
        )
    return (
        "cut_by_cap",
        post_id,
        f"Missed because it scored {rel:g} but was cut by the ranking.",
        [
            f"Causes: the Low cap of {ctx.settings.digest.low_max}, the "
            f"{ctx.settings.rank.window_hours}-hour window, or it repeated a story sent in "
            f"the last {ctx.settings.rank.repeat_window_days} days."
        ],
    )


def _lookup(ctx: RunContext, post_id: str):
    result = ctx.services.source.fetch_post(post_id)
    units = result.billed_units
    if units:
        ctx.spend("x", "post_read", units, ctx.settings.prices.x_post_read, {"command": "!missed"})
        if result.authors:
            ctx.spend(
                "x",
                "user_read",
                len(result.authors),
                ctx.settings.prices.x_user_read,
                {"command": "!missed"},
            )
    if not result.posts:
        return (
            "unknown",
            post_id,
            "Missed because X did not return the post.",
            ["It may be deleted or from a protected account."],
        )
    post = result.posts[0]
    handle = result.authors.get(post.author_id)
    acct = ctx.conn.execute(
        "SELECT handle, tier FROM accounts WHERE user_id = ?", (post.author_id,)
    ).fetchone()
    if acct is None or acct["tier"] == "bench":
        return _untracked(ctx, post_id, handle or (acct["handle"] if acct else None))
    if post.conversation_id and post.conversation_id != post.post_id:
        why = "it is a reply, and replies are not fetched"
    elif acct["tier"] == "grok":
        why = f"@{acct['handle']} is read by the search lane, which did not cite it"
    else:
        why = f"it was not among the posts read for @{acct['handle']} (per-run cap or timing)"
    return ("not_fetched", post_id, f"Missed because {why}.", [])


def _untracked(ctx: RunContext, post_id: str, handle: str | None):
    if handle is None:
        return ("author_not_tracked", post_id, "Missed because its author is not on your list.", [])
    state = candidates.note(
        ctx.conn, handle, "missed", ctx.now, ctx.settings.list.bench_cooldown_days
    )
    detail = {
        "added": "Added as a candidate for the weekly review.",
        "seen": "Already a candidate; this counts toward the weekly review.",
        "cooling": f"It is on the bench. Send !add @{handle} to bring it back now.",
    }.get(state, "")
    return (
        "author_not_tracked",
        post_id,
        f"Missed because @{handle} is not on your list.",
        [detail] if detail else [],
    )


def _for_link(ctx: RunContext, url: str):
    key = key_for_url(url)
    row = ctx.conn.execute(
        "SELECT story_key FROM stories WHERE story_key = ? OR primary_url = ? OR primary_url = ?",
        (key, url, normalize_url(url)),
    ).fetchone()
    if row is None:
        return (
            "unknown",
            None,
            "Missed because no post from your accounts linked to it.",
            ["Send the X post URL instead, if you saw one."],
        )
    sent = _delivered(ctx, row[0])
    if sent:
        return (None, None, f"Not missed: it was in the {sent} digest.", [])
    return ("cut_by_cap", None, "Missed because the story was cut by the ranking.", [])


def _delivered(ctx: RunContext, story_key: str | None) -> str | None:
    row = ctx.conn.execute(
        "SELECT MAX(d.sent_at), di.section FROM digest_items di "
        "JOIN digests d ON d.digest_id = di.digest_id JOIN stories s ON s.story_id = di.story_id "
        "WHERE s.story_key = ?",
        (story_key,),
    ).fetchone()
    if not row or row[0] is None:
        return None
    when = parse_iso(row[0]).astimezone(ctx.settings.tz)
    return f"{when:%a %-d %b %H:%M} ({row[1].capitalize()})"
