from datetime import datetime

import pytest

from xdigest import messages
from xdigest.errors import MessageError
from xdigest.models import Message, WrittenItem


def item(section="important", **kw):
    base = dict(
        story_id=1,
        section=section,
        title="T",
        type="paper",
        body="Finding.",
        link="https://example.org/p",
        score=9.0,
        why_it_matters="Because.",
    )
    return WrittenItem(**{**base, **kw})


@pytest.mark.parametrize("text", ["Hi there, here is your digest", "Hello! News", "Good morning"])
def test_greeting_rejected(text):
    with pytest.raises(MessageError, match="greeting"):
        messages.check(Message(text, "notice"))


def test_signoff_rejected():
    with pytest.raises(MessageError, match="sign-off"):
        messages.check(Message("Done.\nThanks!", "notice"))


def test_item_without_link_rejected():
    with pytest.raises(MessageError, match="no link"):
        messages.check(Message("**T** · paper\nFinding.", "item"))


def test_low_line_without_link_rejected():
    with pytest.raises(MessageError, match="Low line"):
        messages.check(Message("Low\n- T: thing.", "low"))


def test_over_length_rejected():
    with pytest.raises(MessageError, match="over 2000"):
        messages.check(Message("x" * 2001, "notice"))


def test_reply_must_repeat_command():
    with pytest.raises(MessageError, match="repeat"):
        messages.check(Message("Dropped @a.\nOk.", "reply"))
    m = messages.command_reply("Dropped @a.", "!drop @a", datetime(2026, 12, 18, 9, 5))
    assert m.text.splitlines()[1] == "You asked: !drop @a at Fri 18 Dec 09:05."


def test_header_is_the_only_notifying_digest_message():
    assert not messages.header(datetime(2026, 12, 18, 17), 1, 2, 3).silent
    assert messages.medium_item(item("medium")).silent
    assert messages.important_item(item())[0].silent


def test_title_line_marks_outside_list_and_account_count():
    text = messages.important_item(item(outside_list=True, n_accounts=3))[0].text
    assert text.splitlines()[0] == "**T** · paper · outside your list · 3 of your accounts"


def test_long_important_item_is_split_not_cut():
    body = " ".join(f"Sentence {i} has detail." for i in range(150))
    parts = messages.important_item(item(body=body))
    assert len(parts) == 2
    assert all(len(p.text) <= messages.DISCORD_LIMIT for p in parts)
    joined = " ".join(p.text.replace("\n", " ") for p in parts)
    assert all(f"Sentence {i} has detail." in joined for i in range(150))
    assert parts[-1].reactions == ["👍", "👎"] and parts[0].reactions == []


def test_low_list_splits_across_messages():
    items = [item("low", story_id=i, title=f"Title {i}", body="x" * 150) for i in range(30)]
    parts = messages.low_list(items)
    assert len(parts) > 1 and parts[0].text.startswith("Low\n")
    assert sum(p.text.count("\n- ") + p.text.startswith("- ") for p in parts) == 30


def test_failure_and_budget_formats():
    f = messages.failure("fetch", "X API returned 401.", "set X_BEARER_TOKEN")
    assert f.text == "Run failed at fetch. Cause: X API returned 401. Fix: set X_BEARER_TOKEN."
    b = messages.budget_notice(38.2, 35, 1, "skip thread fetch")
    assert b.text == (
        "Budget: X API projected at 38.20 of 35 USD. "
        "Switched to level 1: skip thread fetch. No action needed."
    )
