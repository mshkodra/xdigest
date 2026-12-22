"""Every bot message is built and rule-checked here (system overview section 3).

Builders call `check()` on what they return, so no unchecked message can leave this module.
"""

from __future__ import annotations

import re
from datetime import datetime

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


# --- digest ---------------------------------------------------------------------------------


def header(when: datetime, important: int, medium: int, low: int) -> Message:
    text = f"Digest · {when:%a %H:%M} · {important} important, {medium} medium, {low} low"
    return check(Message(text, "header", silent=False))


def important_item(item: WrittenItem) -> list[Message]:
    """Own message, up to 4 sentences plus why-it-matters. Split rather than cut if too long."""
    lines = [_title_line(item), item.body]
    if item.why_it_matters:
        lines.append(f"Why it matters: {item.why_it_matters}")
    lines.append(" · ".join(x for x in (item.link, item.thread_link) if x))
    text = "\n".join(lines)
    if len(text) <= DISCORD_LIMIT:
        return [check(Message(text, "item", reactions=list(FEEDBACK)))]
    parts = split_text(text, DISCORD_LIMIT)
    out = [check(Message(p, "item_part")) for p in parts[:-1]]
    out.append(check(Message(parts[-1], "item", reactions=list(FEEDBACK))))
    return out


def medium_item(item: WrittenItem) -> Message:
    text = f"{_title_line(item)}\n{item.body} {item.link}"
    return check(Message(text, "item", reactions=list(FEEDBACK)))


def low_list(items: list[WrittenItem]) -> list[Message]:
    """One shared message titled 'Low', split across messages past the length limit."""
    if not items:
        return []
    lines = [f"- {it.title}: {_clause(it.body)} {it.link}" for it in items]
    chunks: list[list[str]] = [["Low"]]
    for line in lines:
        if len("\n".join([*chunks[-1], line])) > DISCORD_LIMIT:
            chunks.append([])
        chunks[-1].append(line)
    return [check(Message("\n".join(c), "low")) for c in chunks]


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


def split_text(text: str, limit: int) -> list[str]:
    """Split at line, then sentence, then word boundaries so each part fits. Never drops text."""
    parts: list[str] = []
    current: str | None = None
    for sep, piece in _tokens(text, limit):
        if current is not None and len(current) + len(sep) + len(piece) <= limit:
            current += sep + piece
            continue
        if current is not None:
            parts.append(current)
        current = piece
    if current is not None:
        parts.append(current)
    return parts


def _tokens(text: str, limit: int) -> list[tuple[str, str]]:
    """(separator, piece) pairs: lines, broken into sentences then words only when too long."""
    out: list[tuple[str, str]] = []
    for line in text.split("\n"):
        pieces = [line]
        if len(line) > limit:
            pieces = []
            for sentence in re.split(r"(?<=[.!?])\s+", line):
                pieces += sentence.split(" ") if len(sentence) > limit else [sentence]
        out.append(("\n", pieces[0]))
        out += [(" ", p) for p in pieces[1:]]
    return out


def _title_line(item: WrittenItem) -> str:
    parts = [f"**{item.title}**", item.type]
    if item.outside_list:
        parts.append("outside your list")
    if item.section == "important" and item.n_accounts >= 2:
        parts.append(f"{item.n_accounts} of your accounts")
    return " · ".join(parts)


def _clause(body: str) -> str:
    return _strip_dot(body.strip().split("\n")[0]) + "."


def _strip_dot(text: str) -> str:
    return text.strip().rstrip(".")
