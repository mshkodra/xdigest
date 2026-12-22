"""Weekly list review (section 8): proposals posted with ✅ ❌, applied only once approved.

`decide` is called by inbox when the owner reacts. `run` builds the week's proposals (M4).
"""

from __future__ import annotations

import json
from datetime import date, timedelta

from xdigest import handles, messages
from xdigest.config import WEEKDAYS
from xdigest.db import iso, kv_get, kv_set
from xdigest.pipeline import proposals
from xdigest.pipeline.context import RunContext

LAST_REVIEW = "last_review_week"
EXPIRE_DAYS = 7  # section 3.4: unanswered proposals expire after 7 days

TIER_FOR = {"bench": "bench", "move_to_grok": "grok", "promote": "core"}


def decide(ctx: RunContext, proposal_id: int, *, approved: bool) -> None:
    p = ctx.conn.execute(
        "SELECT * FROM review_proposals WHERE proposal_id = ? AND status = 'pending'",
        (proposal_id,),
    ).fetchone()
    if p is None:
        return
    if approved:
        _apply(ctx, p)
    status = "approved" if approved else "rejected"
    ctx.conn.execute(
        "UPDATE review_proposals SET status = ?, decided_at = ? WHERE proposal_id = ?",
        (status, iso(ctx.now), proposal_id),
    )
    if p["action"] == "add":
        ctx.conn.execute(
            "UPDATE candidates SET status = ? WHERE handle = ? COLLATE NOCASE",
            (status, p["handle"]),
        )
    ctx.conn.commit()
    ctx.stats[f"proposals_{status}"] = ctx.stats.get(f"proposals_{status}", 0) + 1


def _apply(ctx: RunContext, p) -> None:
    if p["action"] == "add":
        row = ctx.conn.execute(
            "SELECT handle FROM accounts WHERE handle = ? COLLATE NOCASE", (p["handle"],)
        ).fetchone()
        if row:
            _set_tier(ctx, row[0], "probation", None)
        else:
            handles.resolve_and_add(
                ctx.conn,
                ctx.settings,
                ctx.services.source,
                p["handle"],
                ctx.now,
                tier="probation",
                origin="candidate",
                command="review",
                run_id=ctx.run_id,
            )
        if p["replaces_handle"]:
            _set_tier(ctx, p["replaces_handle"], "bench", "replaced")
    else:
        reason = "review" if p["action"] == "bench" else None
        _set_tier(ctx, p["handle"], TIER_FOR[p["action"]], reason)


def _set_tier(ctx: RunContext, handle: str, tier: str, reason: str | None) -> None:
    ctx.conn.execute(
        "UPDATE accounts SET tier = ?, tier_changed_at = ?, bench_reason = ? "
        "WHERE handle = ? COLLATE NOCASE",
        (tier, iso(ctx.now), reason, handle),
    )


def run(ctx: RunContext, *, force: bool = False) -> None:
    """First run on or after `schedule.review_day` each week (or any time with `force`)."""
    week = _review_date(ctx)
    last = kv_get(ctx.conn, LAST_REVIEW)
    if not force and last is not None and last >= week.isoformat():
        return
    ctx.stats["proposals_expired"] = ctx.conn.execute(
        "UPDATE review_proposals SET status = 'expired', decided_at = ? WHERE status = "
        "'pending' AND created_at < ?",
        (iso(ctx.now), iso(ctx.now - timedelta(days=EXPIRE_DAYS))),
    ).rowcount
    ctx.conn.execute(
        "UPDATE candidates SET status = 'new' WHERE status = 'proposed' AND "
        "handle NOT IN (SELECT handle FROM review_proposals WHERE status = "
        "'pending')"
    )
    ctx.stats["candidates_added"] = proposals.note_referenced(ctx) + proposals.note_swept(ctx)
    chosen = proposals.choose(ctx)
    for prop in chosen:
        ctx.conn.execute(
            "INSERT INTO review_proposals (created_at, action, handle, replaces_handle, "
            "evidence, status) VALUES (?, ?, ?, ?, ?, 'pending')",
            (
                iso(ctx.now),
                prop.action,
                prop.handle,
                prop.replaces_handle,
                json.dumps({"decision": prop.decision, "evidence": prop.evidence}),
            ),
        )
        if prop.action == "add":
            ctx.conn.execute(
                "UPDATE candidates SET status = 'proposed', last_proposed_at = ? "
                "WHERE handle = ? COLLATE NOCASE",
                (iso(ctx.now), prop.handle),
            )
    kv_set(ctx.conn, LAST_REVIEW, week.isoformat())
    ctx.conn.commit()
    ctx.stats["proposals_posted"] = _post_unsent(ctx)
    ctx.stats["review_week"] = week.isoformat()


def _post_unsent(ctx: RunContext) -> int:
    """Post pending proposals that have no message yet (new ones, or a failed earlier post)."""
    n = 0
    for pid, ev in ctx.conn.execute(
        "SELECT proposal_id, evidence FROM review_proposals WHERE status = 'pending' AND "
        "message_id IS NULL ORDER BY proposal_id"
    ).fetchall():
        ev = json.loads(ev)
        msg = messages.proposal(ev["decision"], ev["evidence"])
        mid = ctx.services.notifier.send_text(msg.text, reactions=msg.reactions, silent=True)
        ctx.conn.execute(
            "UPDATE review_proposals SET message_id = ? WHERE proposal_id = ?", (mid, pid)
        )
        ctx.conn.commit()
        n += 1
    return n


def _review_date(ctx: RunContext) -> date:
    """The most recent `review_day` on or before today, local time."""
    today = ctx.now.astimezone(ctx.settings.tz).date()
    target = WEEKDAYS.index(ctx.settings.schedule.review_day)
    return today - timedelta(days=(today.weekday() - target) % 7)
