"""Inbox against the real Discord REST client and an in-memory Discord channel."""

from datetime import timedelta

import pytest

from xdigest import messages
from xdigest.db import iso, kv_get
from xdigest.notify.discord import DiscordError, DiscordRestNotifier
from xdigest.notify.fake import FakeDiscordServer
from xdigest.pipeline import inbox
from xdigest.pipeline.runner import execute


@pytest.fixture
def server():
    return FakeDiscordServer()


@pytest.fixture
def live(ctx, server):
    """A delivered digest in the fake channel; returns the item message ids. No sweep."""
    from dataclasses import replace

    ctx.settings = replace(ctx.settings, models=replace(ctx.settings.models, sweep=""))
    ctx.services.notifier = DiscordRestNotifier(
        "tok", server.channel_id, server.owner_id, transport=server, sleep=lambda s: None
    )
    execute(ctx)
    return [
        r[0]
        for r in ctx.conn.execute(
            "SELECT message_id FROM digest_items WHERE message_id IS NOT NULL ORDER BY rank"
        )
    ]


def _again(ctx):
    ctx.stats = {}
    inbox.run(ctx)


def _feedback(ctx):
    return dict(
        ctx.conn.execute(
            "SELECT di.message_id, f.value FROM feedback f JOIN digest_items di USING (item_id)"
        )
    )


def _replies(server):
    return [
        m["content"]
        for m in server.messages.values()
        if m["author"]["bot"] and "\nYou asked: " in m["content"]
    ]


def test_reactions_are_state_and_removal_is_honoured(ctx, server, live):
    a, b = live[0], live[1]
    server.owner_reacts(a, "👍")
    server.owner_reacts(b, "👎")
    _again(ctx)
    assert _feedback(ctx) == {a: 1, b: -1}
    server.owner_reacts(a, "👎")  # both: no opinion
    server.owner_reacts(b, "👎", present=False)  # removed
    _again(ctx)
    assert _feedback(ctx) == {}
    server.owner_reacts(a, "👍", present=False)
    _again(ctx)
    assert _feedback(ctx) == {a: -1}


def test_feedback_outside_the_window_is_not_read(ctx, server, live):
    server.owner_reacts(live[0], "👍")
    ctx.now += timedelta(days=ctx.settings.discord.feedback_window_days + 1)
    _again(ctx)
    assert _feedback(ctx) == {}


def test_commands_apply_once_with_reply_and_check_mark(ctx, server, live):
    status = server.owner_says("!status")
    server.owner_says("!drop @ada_ml", author_id="777")  # not the owner
    server.owner_says("just a note")
    _again(ctx)
    replies = _replies(server)
    assert len(replies) == 1 and replies[0].startswith("7 accounts. ")
    assert replies[0].splitlines()[1].startswith("You asked: !status at ")
    assert ctx.stats["commands_ignored"] == 2
    assert server.messages[status]["reactions"][0]["emoji"]["name"] == "✅"
    tier = ctx.conn.execute("SELECT tier FROM accounts WHERE handle = 'ada_ml'").fetchone()[0]
    assert tier == "core"
    _again(ctx)
    assert len(_replies(server)) == 1 and ctx.stats["commands_applied"] == 0
    human = [i for i, m in server.messages.items() if not m["author"]["bot"]]
    assert kv_get(ctx.conn, inbox.DISCORD_CURSOR) == max(human, key=int)
    for m in server.messages.values():
        if m["author"]["bot"] and not m.get("embeds"):
            messages.check(
                messages.Message(m["content"], "reply" if "You asked" in m["content"] else "text")
            )


def test_drop_then_add_back(ctx, server, live):
    server.owner_says("!drop @ada_ml")
    _again(ctx)
    row = ctx.conn.execute("SELECT tier, bench_reason FROM accounts WHERE handle = 'ada_ml'")
    assert tuple(row.fetchone()) == ("bench", "manual")
    server.owner_says("!add @ADA_ML")
    _again(ctx)
    assert ctx.conn.execute("SELECT tier, source FROM accounts WHERE handle = 'ada_ml'").fetchone()[
        :
    ] == ("probation", "manual")
    reply = _replies(server)[-1]
    assert reply.startswith("Added @ada_ml on a 14-day trial, ends ")


def test_add_unknown_handle_and_help(ctx, server, live):
    server.owner_says("!add @nobody_here")
    server.owner_says("!help")
    server.owner_says("!frobnicate")
    _again(ctx)
    r = _replies(server)
    assert r[0].startswith("Not added: no X account is called @nobody_here.")
    assert r[1].startswith("Five commands:") and len(r[1].splitlines()) == 7
    assert r[2].startswith("Unknown command !frobnicate.")


def test_reply_that_failed_to_post_is_resent_not_reapplied(ctx, server, live):
    from xdigest.http import Response

    server.owner_says("!drop @kernel_kat")
    real, failing = server.request, {"n": 2}

    def flaky(method, url, **kw):
        if method == "POST" and failing["n"]:
            failing["n"] -= 1
            return Response(500, {}, None)
        return real(method, url, **kw)

    server.request = flaky
    with pytest.raises(DiscordError):
        inbox.run(ctx)
    assert (
        ctx.conn.execute("SELECT tier FROM accounts WHERE handle = 'kernel_kat'").fetchone()[0]
        == "bench"
    )
    ctx.conn.execute("UPDATE accounts SET tier = 'core' WHERE handle = 'kernel_kat'")
    _again(ctx)
    assert len(_replies(server)) == 1
    assert (
        ctx.conn.execute("SELECT tier FROM accounts WHERE handle = 'kernel_kat'").fetchone()[0]
        == "core"
    )  # not applied a second time


@pytest.mark.parametrize(
    ("url", "diagnosis", "starts"),
    [
        ("https://x.com/lab_ledger/status/9011", "scored_low", "Missed because it scored 1 of 10"),
        (
            "https://x.com/bench_bo/status/9014",
            "author_not_tracked",
            "Missed because @bench_bo is not on your list.",
        ),
        (
            "https://x.com/tokens_tom/status/9013",
            "not_fetched",
            "Missed because @tokens_tom is read by the search lane",
        ),
        ("https://x.com/someone/status/1", "unknown", "Missed because X did not return the post."),
        ("https://nowhere.example/a", "unknown", "Missed because no post from your accounts"),
    ],
)
def test_missed(ctx, server, live, url, diagnosis, starts):
    server.owner_says(f"!missed {url}")
    _again(ctx)
    assert _replies(server)[-1].startswith(starts)
    assert ctx.conn.execute("SELECT diagnosis FROM misses").fetchone()[0] == diagnosis


def test_missed_post_with_no_digest_since_it_was_read(ctx, server, live):
    ctx.conn.execute("DELETE FROM digest_items")
    ctx.conn.execute("DELETE FROM digests")
    server.owner_says("!missed https://x.com/ada_ml/status/9002")
    _again(ctx)
    assert _replies(server)[-1].startswith("Not missed yet: it scored 9 and no digest has been")


def test_missed_post_that_was_delivered(ctx, server, live):
    server.owner_says("!missed https://x.com/ada_ml/status/9002")
    _again(ctx)
    assert _replies(server)[-1].startswith("Not missed: it was in the ")


def test_scored_low_miss_becomes_a_positive_example(ctx, server, live):
    from xdigest.pipeline.fewshot import block

    server.owner_says("!missed https://x.com/lab_ledger/status/9011")
    _again(ctx)
    text = block(ctx.conn, 5)
    positives = text.split("not useful")[0]
    assert "Missed post" in positives


def test_benched_long_ago_becomes_a_candidate(ctx, server, live):
    old = iso(ctx.now - timedelta(days=ctx.settings.list.bench_cooldown_days + 1))
    ctx.conn.execute("UPDATE accounts SET tier_changed_at = ? WHERE handle = 'bench_bo'", (old,))
    server.owner_says("!missed https://x.com/bench_bo/status/9014")
    _again(ctx)
    assert "candidate" in _replies(server)[-1]
    assert (
        ctx.conn.execute("SELECT status FROM candidates WHERE handle = 'bench_bo'").fetchone()[0]
        == "new"
    )
