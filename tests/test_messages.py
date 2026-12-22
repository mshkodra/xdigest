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


def _card(message):
    (card,) = message.embeds
    return card


def test_card_footer_marks_outside_list_and_account_count():
    card = _card(messages.important_item(item(outside_list=True, n_accounts=3))[0])
    assert card["footer"]["text"] == "Important · paper · outside your list · 3 of your accounts"
    assert card["title"] == "T" and card["url"].startswith("https://")


def test_card_quotes_the_lead_post_with_links():
    it = item(
        quote_handle="ada_ml",
        quote_text="New **paper**: 3.1x\n# not a heading",
        quote_url="https://x.com/ada_ml/status/1",
    )
    desc = _card(messages.medium_item(it))["description"]
    assert "> **@ada_ml**\n> New \\*\\*paper\\*\\*: 3.1x\n> \\# not a heading" in desc
    assert desc.endswith(
        "[Source](https://example.org/p) · [View post](https://x.com/ada_ml/status/1)"
    )


def test_long_item_drops_the_quote_never_the_summary():
    body = " ".join(f"Sentence {i} has detail." for i in range(150))
    it = item(
        body=body, quote_handle="a", quote_text="q" * 900, quote_url="https://x.com/a/status/1"
    )
    desc = _card(messages.important_item(it)[0])["description"]
    assert len(desc) <= 4096 and all(f"Sentence {i} has detail." in desc for i in range(150))
    assert "> **@a**" not in desc


def test_low_list_splits_across_cards():
    items = [item("low", story_id=i, title=f"Title {i}", body="x" * 150) for i in range(30)]
    parts = messages.low_list(items)
    assert len(parts) > 1 and all(_card(p)["title"] == "Low" for p in parts)
    assert sum(_card(p)["description"].count("• [Title ") for p in parts) == 30
    assert all(p.reactions == [] for p in parts)


def test_item_card_without_link_rejected():
    msg = messages.medium_item(item())
    msg.embeds[0]["url"] = ""
    with pytest.raises(MessageError, match="no link"):
        messages.check(msg)


def test_failure_and_budget_formats():
    f = messages.failure("fetch", "X API returned 401.", "set X_BEARER_TOKEN")
    assert f.text == "Run failed at fetch. Cause: X API returned 401. Fix: set X_BEARER_TOKEN."
    b = messages.budget_notice(38.2, 35, 1, "skip thread fetch")
    assert b.text == (
        "Budget: X API projected at 38.20 of 35 USD. "
        "Switched to level 1: skip thread fetch. No action needed."
    )
