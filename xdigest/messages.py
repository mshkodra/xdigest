"""Every bot message is built and rule-checked here (system overview section 3).

Builders call `check()` on what they return, so no unchecked message can leave this module.
"""

from __future__ import annotations

import re
from datetime import datetime

from xdigest import cards
from xdigest.errors import MessageError
from xdigest.models import Message, WrittenItem

DISCORD_LIMIT = 2000  # Discord's hard limit on message length, not a tunable
FEEDBACK = ["👍", "👎"]
PROPOSAL = ["✅", "❌"]

_GREETING = re.compile(r"^(hi|hello|hey|greetings|dear|good (morning|afternoon|evening))\b", re.I)
_SIGNOFF = re.compile(
    r"^(thanks|thank you|cheers|best|regards|let me know|hope this helps|happy reading)\b", re.I
)
_LINK = re.compile(r"https?://\S+")


def check(message: Message) -> Message:
    """Raise MessageError if `message` breaks a mechanical rule; return it otherwise."""
    if message.embeds:
        _check_embeds(message)
        return message
    text = message.text
    if not text.strip():
        raise MessageError(f"{message.kind} message is empty")
    if len(text) > DISCORD_LIMIT:
        raise MessageError(f"{message.kind} message is {len(text)} chars, over {DISCORD_LIMIT}")
    lines = text.strip().splitlines()
    if _GREETING.match(lines[0].strip()):
        raise MessageError(f"{message.kind} message opens with a greeting: {lines[0]!r}")
    if len(lines) > 1 and _SIGNOFF.match(lines[-1].strip()):
        raise MessageError(f"{message.kind} message ends with a sign-off: {lines[-1]!r}")
    if message.kind == "item" and not _LINK.search(text):
        raise MessageError(f"item has no link: {lines[0]!r}")
    if message.kind == "low":
        for line in lines:
            if line.startswith("- ") and not _LINK.search(line):
                raise MessageError(f"Low line has no link: {line!r}")
    if message.kind == "reply" and (len(lines) < 2 or not lines[1].startswith("You asked: ")):
        raise MessageError("reply does not repeat the command on its second line")
    return message


def _check_embeds(message: Message) -> None:
    for card in message.embeds:
        desc = card.get("description", "")
        if not desc.strip():
            raise MessageError(f"{message.kind} card is empty")
        if len(card.get("title", "")) > cards.TITLE_LIMIT:
            raise MessageError(f"{message.kind} card title is over {cards.TITLE_LIMIT} chars")
        if len(desc) > cards.DESCRIPTION_LIMIT:
            raise MessageError(
                f"{message.kind} card is {len(desc)} chars, over {cards.DESCRIPTION_LIMIT}"
            )
        first = desc.strip().splitlines()[0]
        if _GREETING.match(first):
            raise MessageError(f"{message.kind} card opens with a greeting: {first!r}")
        if message.kind == "item" and not str(card.get("url", "")).startswith("http"):
            raise MessageError(f"item card has no link: {card.get('title')!r}")
        if message.kind == "low":
            for line in desc.splitlines():
                if not re.search(r"\]\(https?://", line):
                    raise MessageError(f"Low line has no link: {line!r}")
    if sum(cards.size(c) for c in message.embeds) > cards.EMBED_TOTAL_LIMIT:
        raise MessageError(f"{message.kind} cards pass {cards.EMBED_TOTAL_LIMIT} chars in all")


# --- digest ---------------------------------------------------------------------------------


def header(when: datetime, important: int, medium: int, low: int) -> Message:
    text = f"Digest · {when:%a %H:%M} · {important} important, {medium} medium, {low} low"
    return check(Message(text, "header", silent=False))


def important_item(item: WrittenItem) -> list[Message]:
    """One card: summary, why it matters, the lead post quoted, links. 👍 👎 on the card."""
    return [check(Message("", "item", reactions=list(FEEDBACK), embeds=[cards.item_card(item)]))]


def medium_item(item: WrittenItem) -> Message:
    return check(Message("", "item", reactions=list(FEEDBACK), embeds=[cards.item_card(item)]))


def low_list(items: list[WrittenItem]) -> list[Message]:
    """One grey card titled 'Low', more cards past Discord's length limit. No reactions."""
    return [check(Message("", "low", embeds=[c])) for c in cards.low_cards(items)] if items else []


def footer(
    posts_read: int, filtered: int, next_run: datetime, spend: float, budget: float
) -> Message:
    text = (
        f"End of digest. {posts_read} posts read, {filtered} filtered out. "
        f"Next: {next_run:%a %H:%M}. Spend: {spend:.2f} of {budget:g} USD."
    )
    return check(Message(text, "footer"))


def nothing_above_bar() -> Message:
    return check(Message("Nothing above the bar.", "notice"))


# --- other bot messages ---------------------------------------------------------------------


def failure(step: str, cause: str, fix: str) -> Message:
    text = f"Run failed at {step}. Cause: {_strip_dot(cause)}. Fix: {_strip_dot(fix)}."
    return check(Message(text, "failure", silent=False))


def budget_notice(projected: float, budget: float, level: int, effect: str) -> Message:
    text = (
        f"Budget: X API projected at {projected:.2f} of {budget:g} USD. "
        f"Switched to level {level}: {_strip_dot(effect)}. No action needed."
    )
    return check(Message(text, "budget", silent=False))


def command_reply(result: str, command: str, sent_at: datetime, body: list[str] = ()) -> Message:
    """Result first, then `You asked: <command> at <time>.`, then any detail lines."""
    lines = [result, f"You asked: {command} at {sent_at:%a %d %b %H:%M}.", *body]
    return check(Message("\n".join(lines), "reply"))


def proposal(decision: str, evidence: str) -> Message:
    """Line 1 the decision as a question, line 2 one line of evidence with numbers."""
    if not decision.endswith("?"):
        raise MessageError(f"proposal decision is not a question: {decision!r}")
    return check(Message(f"{decision}\n{evidence}", "proposal", reactions=list(PROPOSAL)))


# --- helpers --------------------------------------------------------------------------------


def _strip_dot(text: str) -> str:
    return text.strip().rstrip(".")
