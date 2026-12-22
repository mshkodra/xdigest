from datetime import datetime

import pytest

from xdigest import messages
from xdigest.models import Command, Digest, DigestEntry, Reaction, WrittenItem
from xdigest.notify.discord import (
    SUPPRESS_EMBEDS,
    SUPPRESS_NOTIFICATIONS,
    DiscordError,
    DiscordRestNotifier,
)
from xdigest.notify.fake import FakeDiscordServer


def _client(server=None, **kw):
    server = server or FakeDiscordServer()
    sleeps = []
    client = DiscordRestNotifier(
        "tok",
        server.channel_id,
        server.owner_id,
        transport=server,
        sleep=sleeps.append,
        reaction_pause=0.3,
        **kw,
    )
    return client, server, sleeps


def _item(story_id, section="medium"):
    return WrittenItem(
        story_id=story_id,
        section=section,
        title=f"T{story_id}",
        type="post",
        body="Body.",
        link="https://a.example",
        score=7.0,
    )


def _digest():
    return Digest(
        header=messages.header(datetime(2026, 12, 21, 17), 0, 2, 0),
        items=[DigestEntry(i, "medium", [messages.medium_item(_item(i))]) for i in (1, 2)],
        low=[],
        footer=messages.footer(10, 8, datetime(2026, 12, 22, 7), 1.0, 46),
    )


def test_only_the_header_notifies_and_items_get_feedback_reactions():
    client, server, sleeps = _client()
    receipt = client.send_digest(_digest())
    posts = [r for r in server.requests if r[0] == "POST"]
    assert posts[0][3]["flags"] == SUPPRESS_EMBEDS  # header notifies; no link previews
    items, footer = posts[1:-1], posts[-1]
    assert all(p[3]["flags"] == SUPPRESS_NOTIFICATIONS and p[3]["embeds"] for p in items)
    assert footer[3]["flags"] == SUPPRESS_NOTIFICATIONS | SUPPRESS_EMBEDS
    assert all(p[3]["allowed_mentions"] == {"parse": []} for p in posts)
    for mid in receipt.item_ids.values():
        assert [r["emoji"]["name"] for r in server.messages[mid]["reactions"]] == ["👍", "👎"]
    assert sleeps.count(0.3) == 4  # reaction calls are paced


def test_drain_reads_owner_commands_and_reaction_changes():
    client, server, _ = _client()
    receipt = client.send_digest(_digest())
    item = receipt.item_ids[1]
    server.owner_reacts(item, "👍")
    cmd = server.owner_says("!status")
    updates = client.drain_updates(since_message_id=receipt.header_id, watch_message_ids=[item])
    assert Command(cmd, "42", "!status", server.messages[cmd]["timestamp"]) in updates
    assert Reaction(item, "👍", True) in updates and Reaction(item, "👎", False) in updates
    assert not any(isinstance(u, Command) and u.text.startswith("**") for u in updates)  # bot
    server.owner_reacts(item, "👍", present=False)
    later = client.drain_updates(since_message_id=cmd, watch_message_ids=[item])
    assert Reaction(item, "👍", False) in later and not any(isinstance(u, Command) for u in later)


def test_history_pages_back_to_the_oldest_watched_message():
    client, server, _ = _client()
    first = server.owner_says("old")
    for i in range(250):
        server.owner_says(f"m{i}")
    client.drain_updates(since_message_id=None, watch_message_ids=[first])
    gets = [r for r in server.requests if r[0] == "GET"]
    assert len(gets) == 3 and gets[1][2]["before"]


def test_rate_limit_is_waited_out():
    client, server, sleeps = _client()
    server.fail_next = [(429, {"retry_after": 1.5}, {})]
    client.send_text("Budget: test.")
    assert 1.5 in sleeps and len(server.messages) == 1


@pytest.mark.parametrize(
    ("status", "fix"),
    [(401, "DISCORD_BOT_TOKEN"), (403, "Add Reactions"), (404, "DISCORD_CHANNEL_ID")],
)
def test_errors_name_the_fix(status, fix):
    client, server, _ = _client()
    server.fail_next = [(status, {"message": "no"}, {})]
    with pytest.raises(DiscordError, match=fix):
        client.send_text("x")
