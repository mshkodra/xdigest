"""Section 8 rules: every proposal kind, the weekly caps, and no change without approval."""

import json
from datetime import timedelta

from xdigest import messages
from xdigest.db import iso
from xdigest.models import Reaction
from xdigest.pipeline import inbox, review
from xdigest.pipeline.proposals import choose, note_referenced


def _tier(ctx, handle):
    return ctx.conn.execute("SELECT tier FROM accounts WHERE handle = ?", (handle,)).fetchone()[0]


def _refs(ctx, target, referrers=("101", "102", "103")):
    for i, ref in enumerate(referrers):
        pid = f"7{abs(hash((target, ref))) % 10**6}{i}"
        _post(ctx, pid, ref)
        ctx.conn.execute(
            "INSERT INTO account_refs VALUES (?, ?, ?, 'quote', ?)",
            (ref, target, pid, iso(ctx.now - timedelta(days=1))),
        )
    note_referenced(ctx)


def _post(ctx, pid, author, days_ago=1):
    when = iso(ctx.now - timedelta(days=days_ago))
    ctx.conn.execute(
        "INSERT INTO posts (post_id, author_id, created_at, text, urls, mentions, lane, "
        "fetched_at) VALUES (?, ?, ?, 'x', '[]', '[]', 'api', ?)",
        (pid, author, when, when),
    )


def _item(ctx, author, *, thumbs=None, days_ago=1):
    """A delivered digest item whose story contains one post by `author`."""
    when = iso(ctx.now - timedelta(days=days_ago))
    pid = str(600000 + ctx.conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0])
    _post(ctx, pid, author, days_ago)
    sid = ctx.conn.execute(
        "INSERT INTO stories (story_key, first_seen_at, last_seen_at) VALUES (?, ?, ?)",
        (f"k{pid}", when, when),
    ).lastrowid
    ctx.conn.execute("INSERT INTO story_posts VALUES (?, ?)", (sid, pid))
    did = ctx.conn.execute(
        "INSERT INTO digests (run_id, sent_at, header_message_id, posts_read,"
        " posts_filtered) VALUES (?, ?, '1', 0, 0)",
        (_run(ctx, when), when),
    ).lastrowid
    iid = ctx.conn.execute(
        "INSERT INTO digest_items (digest_id, story_id, section, rank, score, "
        "message_id, body) VALUES (?, ?, 'medium', 1, 7, ?, 'b')",
        (did, sid, f"m{pid}"),
    ).lastrowid
    if thumbs:
        ctx.conn.execute(
            "INSERT INTO feedback (item_id, value, created_at) VALUES (?, ?, ?)",
            (iid, thumbs, when),
        )


def _run(ctx, when):
    return ctx.conn.execute(
        "INSERT INTO runs (kind, started_at, status) VALUES ('run', ?, 'ok')", (when,)
    ).lastrowid


def _posted(ctx):
    return [m.text for _, m in ctx.services.notifier.sent if m.kind == "text"]


def _react(ctx, emoji):
    mids = [
        r[0]
        for r in ctx.conn.execute(
            "SELECT message_id FROM review_proposals WHERE status = 'pending'"
        )
    ]
    ctx.services.notifier.updates = [Reaction(m, emoji, True) for m in mids]
    inbox.run(ctx)


def test_referenced_handle_is_proposed_and_added_only_on_approval(ctx):
    _refs(ctx, "newcomer_nia")
    ctx.services.source.accounts.append({"user_id": "130", "handle": "newcomer_nia"})
    review.run(ctx)
    (text,) = _posted(ctx)
    assert text.splitlines()[0] == "Add @newcomer_nia?"
    assert text.splitlines()[1].startswith("Referenced by 3 of your accounts in 30 days")
    messages.check(messages.Message(text, "proposal"))
    assert (
        ctx.conn.execute("SELECT COUNT(*) FROM accounts WHERE handle = 'newcomer_nia'").fetchone()[
            0
        ]
        == 0
    )
    _react(ctx, "✅")
    assert _tier(ctx, "newcomer_nia") == "probation"
    assert ctx.conn.execute("SELECT status FROM candidates").fetchone()[0] == "approved"


def test_two_referrers_are_not_enough(ctx):
    _refs(ctx, "newcomer_nia", ("101", "102"))
    review.run(ctx)
    assert _posted(ctx) == []


def test_at_most_three_adds_and_three_drops(ctx):
    for h in ("c1", "c2", "c3", "c4", "c5"):
        _refs(ctx, h)
    for i, author in enumerate(("101", "102", "103", "104", "105")):
        for j in range(ctx.settings.list.bench_min_posts):
            _post(ctx, f"8{i}{j:03d}", author)
    actions = [p.action for p in choose(ctx)]
    assert actions.count("add") == 3 and actions.count("bench") == 3


def test_core_account_with_no_items_is_proposed_for_bench(ctx):
    for j in range(ctx.settings.list.bench_min_posts):
        _post(ctx, f"81{j:03d}", "101")
    review.run(ctx)
    assert _posted(ctx)[0].startswith("Bench @ada_ml?\n30 posts read, 0 digest items in 30 days")
    _react(ctx, "❌")
    assert _tier(ctx, "ada_ml") == "core"
    assert ctx.conn.execute("SELECT status FROM review_proposals").fetchone()[0] == "rejected"


def test_expensive_account_is_proposed_for_the_search_lane(ctx):
    _item(ctx, "102")
    ctx.conn.execute(
        "INSERT INTO spend_ledger (ts, provider, kind, units, unit_cost, cost_usd, "
        "meta) VALUES (?, 'x', 'post_read', 600, 0.005, 3.0, ?)",
        (iso(ctx.now - timedelta(days=2)), json.dumps({"handle": "kernel_kat"})),
    )
    review.run(ctx)
    (text,) = _posted(ctx)
    assert text.startswith("Move @kernel_kat to the search lane?\n6.00 USD per useful item")
    _react(ctx, "✅")
    assert _tier(ctx, "kernel_kat") == "grok"


def test_trial_end_promotes_or_benches(ctx):
    ended = iso(ctx.now - timedelta(days=ctx.settings.list.probation_days + 1))
    ctx.conn.execute("UPDATE accounts SET tier_changed_at = ? WHERE handle = 'eval_eli'", (ended,))
    assert [(p.action, p.handle) for p in choose(ctx)] == [("bench", "eval_eli")]
    _item(ctx, "106", thumbs=1)
    assert [(p.action, p.handle) for p in choose(ctx)] == [("promote", "eval_eli")]


def test_trial_not_over_proposes_nothing(ctx):
    assert choose(ctx) == []


def test_full_list_add_names_the_account_it_replaces(ctx, settings):
    from dataclasses import replace

    ctx.settings = replace(settings, list=replace(settings.list, max_active=6))
    _refs(ctx, "newcomer_nia")
    (p,) = choose(ctx)
    assert p.replaces_handle and p.decision.startswith("Add @newcomer_nia and bench @")


def test_review_runs_once_a_week_and_proposals_expire(ctx):
    _refs(ctx, "newcomer_nia")
    review.run(ctx)
    review.run(ctx)
    assert len(_posted(ctx)) == 1
    ctx.now += timedelta(days=8)
    review.run(ctx)
    statuses = [
        r[0] for r in ctx.conn.execute("SELECT status FROM review_proposals ORDER BY proposal_id")
    ]
    assert statuses == ["expired", "pending"]  # re-proposed the next week


def test_swept_author_with_a_thumbs_up_becomes_a_candidate(ctx):
    from xdigest.pipeline.proposals import note_swept

    for n in range(2):
        rid = _run(ctx, iso(ctx.now))
        ctx.conn.execute(
            "INSERT INTO posts (post_id, author_id, author_handle, created_at, text, lane, "
            "run_id, fetched_at) VALUES (?, 'h:sweepy', 'sweepy', ?, 'x', 'grok', ?, ?)",
            (f"95{n}", iso(ctx.now), rid, iso(ctx.now)),
        )
    assert note_swept(ctx) == 0  # no 👍 yet
    sid = ctx.conn.execute(
        "INSERT INTO stories (story_key, first_seen_at, last_seen_at) VALUES ('s', 't', 't')"
    ).lastrowid
    ctx.conn.execute("INSERT INTO story_posts VALUES (?, '950')", (sid,))
    did = ctx.conn.execute(
        "INSERT INTO digests (run_id, sent_at, header_message_id, posts_read, "
        "posts_filtered) VALUES (?, ?, '1', 0, 0)",
        (_run(ctx, iso(ctx.now)), iso(ctx.now)),
    ).lastrowid
    iid = ctx.conn.execute(
        "INSERT INTO digest_items (digest_id, story_id, section, rank, score, "
        "body) VALUES (?, ?, 'medium', 1, 7, 'b')",
        (did, sid),
    ).lastrowid
    ctx.conn.execute("INSERT INTO feedback (item_id, value, created_at) VALUES (?, 1, 't')", (iid,))
    assert note_swept(ctx) == 1
    (p,) = choose(ctx)
    assert p.decision == "Add @sweepy?" and "discovery sweeps" in p.evidence
