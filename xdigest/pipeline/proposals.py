"""Choose the week's list proposals from the section 8 rules. Pure selection: nothing is
posted or applied here (`review` posts them; `review.decide` applies an approved one)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta

from xdigest import candidates
from xdigest.db import iso, parse_iso
from xdigest.list_stats import WINDOW_DAYS, AccountStats, stats
from xdigest.pipeline.context import RunContext

ACTIVE = ("core", "probation")
SWEEPS_FOR_CANDIDATE = 2  # section 8, rule 1


@dataclass
class Proposal:
    action: str  # add, bench, move_to_grok, promote
    handle: str
    decision: str
    evidence: str
    replaces_handle: str | None = None


def note_referenced(ctx: RunContext) -> int:
    """Rule 1: off-list handles referenced by enough distinct tracked accounts in 30 days."""
    since = iso(ctx.now - timedelta(days=WINDOW_DAYS))
    rows = ctx.conn.execute(
        "SELECT r.target_handle, COUNT(DISTINCT r.referrer_id) FROM account_refs r "
        "JOIN accounts a ON a.user_id = r.referrer_id WHERE r.created_at >= ? "
        "AND a.tier IN ('core', 'probation') GROUP BY lower(r.target_handle) HAVING COUNT("
        "DISTINCT r.referrer_id) >= ?",
        (since, ctx.settings.list.candidate_min_referrers),
    )
    cool = ctx.settings.list.bench_cooldown_days
    return sum(candidates.note(ctx.conn, h, "refs", ctx.now, cool) == "added" for h, _ in rows)


def note_swept(ctx: RunContext) -> int:
    """Rule 1: off-list authors seen in 2+ discovery sweeps (runs) with a 👍 on one of them."""
    since = iso(ctx.now - timedelta(days=WINDOW_DAYS))
    rows = ctx.conn.execute(
        "SELECT p.author_handle FROM posts p LEFT JOIN accounts a ON a.user_id = p.author_id "
        "WHERE p.lane = 'grok' AND a.user_id IS NULL AND p.fetched_at >= ? "
        "GROUP BY lower(p.author_handle) HAVING COUNT(DISTINCT p.run_id) >= ? AND EXISTS ("
        "  SELECT 1 FROM posts q JOIN story_posts sp ON sp.post_id = q.post_id "
        "  JOIN digest_items di ON di.story_id = sp.story_id "
        "  JOIN feedback f ON f.item_id = di.item_id AND f.value = 1 "
        "  WHERE lower(q.author_handle) = lower(p.author_handle))",
        (since, SWEEPS_FOR_CANDIDATE),
    )
    cool = ctx.settings.list.bench_cooldown_days
    return sum(candidates.note(ctx.conn, h, "sweep", ctx.now, cool) == "added" for (h,) in rows)


def choose(ctx: RunContext) -> list[Proposal]:
    cfg = ctx.settings.list
    pending = {
        r[0].lower()
        for r in ctx.conn.execute("SELECT handle FROM review_proposals WHERE status = 'pending'")
    }
    numbers = [s for s in stats(ctx.conn, ctx.now) if s.handle.lower() not in pending]
    drops = _drops(ctx, numbers)[: cfg.review_max_drops]
    dropped = {p.handle.lower() for p in drops}
    active = sum(s.tier in ACTIVE for s in numbers) + len(pending) - len(dropped)
    replaceable = sorted(
        (s for s in numbers if s.tier == "core" and s.handle.lower() not in dropped),
        key=lambda s: -s.cost_per_useful,
    )
    adds = []
    for handle, evidence in _add_candidates(ctx, pending)[: cfg.review_max_adds]:
        p = Proposal("add", handle, f"Add @{handle}?", evidence)
        if active >= cfg.max_active and replaceable:
            worst = replaceable.pop(0)
            p.replaces_handle = worst.handle
            p.decision = f"Add @{handle} and bench @{worst.handle}?"
            p.evidence += (
                f" The list is full ({cfg.max_active}); @{worst.handle} costs "
                f"{worst.cost_per_useful:.2f} USD per useful item."
            )
        elif active >= cfg.max_active:
            continue
        active += 1
        adds.append(p)
    return adds + drops + _promotions(ctx, numbers)


def _add_candidates(ctx: RunContext, pending: set[str]) -> list[tuple[str, str]]:
    since = iso(ctx.now - timedelta(days=WINDOW_DAYS))
    out = []
    for handle, sources in ctx.conn.execute(
        "SELECT handle, sources FROM candidates WHERE status = 'new' ORDER BY first_seen_at"
    ):
        if handle.lower() in pending:
            continue
        sources = json.loads(sources)
        refs = ctx.conn.execute(
            "SELECT COUNT(DISTINCT referrer_id), SUM(kind = 'quote'), SUM(kind = 'mention') "
            "FROM account_refs WHERE lower(target_handle) = lower(?) AND created_at >= ?",
            (handle, since),
        ).fetchone()
        parts = []
        if refs[0]:
            parts.append(
                f"Referenced by {refs[0]} of your accounts in {WINDOW_DAYS} days "
                f"({refs[1] or 0} quotes, {refs[2] or 0} mentions)."
            )
        if "sweep" in sources:
            parts.append("Found by discovery sweeps, and you marked one of their posts 👍.")
        if "missed" in sources:
            n = ctx.conn.execute(
                "SELECT COUNT(*) FROM misses WHERE diagnosis = 'author_not_tracked' AND url LIKE ?",
                (f"%/{handle}/status/%",),
            ).fetchone()[0]
            parts.append(f"You reported {max(n, 1)} missed post{'s' if n > 1 else ''} by them.")
        weight = (refs[0] or 0) + (10 if "missed" in sources else 0)
        out.append((weight, handle, " ".join(parts) or "Seen in discovery."))
    out.sort(key=lambda t: -t[0])
    return [(h, e) for _, h, e in out]


def _drops(ctx: RunContext, numbers: list[AccountStats]) -> list[Proposal]:
    cfg = ctx.settings.list
    out = []
    for s in numbers:
        if s.tier == "probation" and _trial_over(ctx, s) and not _passes_trial(ctx, s):
            t = _trial(ctx, s)
            out.append(
                Proposal(
                    "bench",
                    s.handle,
                    f"Bench @{s.handle} after its trial?",
                    f"Trial ended {_day(ctx, _trial_end(ctx, s))}: "
                    f"{t.digest_items} digest items, {t.thumbs_up} 👍, "
                    f"{t.posts_fetched} posts read for {t.cost_usd:.2f} USD.",
                )
            )
        elif s.tier == "core" and s.posts_fetched >= cfg.bench_min_posts and not s.digest_items:
            out.append(
                Proposal(
                    "bench",
                    s.handle,
                    f"Bench @{s.handle}?",
                    f"{s.posts_fetched} posts read, 0 digest items in "
                    f"{WINDOW_DAYS} days, {s.cost_usd:.2f} USD.",
                )
            )
        elif s.tier == "core" and s.useful and s.cost_per_useful > cfg.grok_move_cost_per_useful:
            out.append(
                Proposal(
                    "move_to_grok",
                    s.handle,
                    f"Move @{s.handle} to the search lane?",
                    f"{s.cost_per_useful:.2f} USD per useful item: {s.cost_usd:.2f} "
                    f"USD for {s.digest_items} digest items and {s.thumbs_up} 👍 in "
                    f"{WINDOW_DAYS} days.",
                )
            )
    return out


def _promotions(ctx: RunContext, numbers: list[AccountStats]) -> list[Proposal]:
    out = []
    for s in numbers:
        if s.tier == "probation" and _trial_over(ctx, s) and _passes_trial(ctx, s):
            t = _trial(ctx, s)
            out.append(
                Proposal(
                    "promote",
                    s.handle,
                    f"Keep @{s.handle} as a core account?",
                    f"Trial ended {_day(ctx, _trial_end(ctx, s))}: "
                    f"{t.digest_items} digest items, {t.thumbs_up} 👍.",
                )
            )
    return out


def _trial_end(ctx: RunContext, s: AccountStats) -> datetime:
    return parse_iso(s.tier_changed_at) + timedelta(days=ctx.settings.list.probation_days)


def _trial_over(ctx: RunContext, s: AccountStats) -> bool:
    return _trial_end(ctx, s) <= ctx.now


def _trial(ctx: RunContext, s: AccountStats) -> AccountStats:
    return stats(ctx.conn, ctx.now, since=parse_iso(s.tier_changed_at), handle=s.handle)[0]


def _passes_trial(ctx: RunContext, s: AccountStats) -> bool:
    t = _trial(ctx, s)
    return t.digest_items >= 2 or t.thumbs_up >= 1


def _day(ctx: RunContext, when: datetime) -> str:
    return f"{when.astimezone(ctx.settings.tz):%-d %b}"
