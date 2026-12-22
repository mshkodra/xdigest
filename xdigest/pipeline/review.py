"""Weekly list review (section 8): proposals posted with ✅ ❌, applied only once approved.

`decide` is called by inbox when the owner reacts. `run` builds the week's proposals (M4).
"""

from __future__ import annotations

from xdigest import handles
from xdigest.db import iso
from xdigest.pipeline.context import RunContext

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


def run(ctx: RunContext) -> None:
    return None
