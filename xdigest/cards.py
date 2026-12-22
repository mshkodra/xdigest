"""Discord embed layout for digest items (one card per story). Pure formatting; the builders
in `messages.py` call these and check the result. Limits are Discord's, not tunables."""

from __future__ import annotations

import re

from xdigest.models import WrittenItem

TITLE_LIMIT = 256
DESCRIPTION_LIMIT = 4096
EMBED_TOTAL_LIMIT = 6000
COLORS = {"important": 0xE5484D, "medium": 0xF5A524, "low": 0x8B8D98}
_MARKDOWN = re.compile(r"([\\*_~`|\[\]])")
_LINE_START = re.compile(r"^([#>\-+]|\d+\.)", re.M)


def escape(text: str) -> str:
    """Show tweet text literally: no stray bold, strikethrough, headings or lists."""
    return _LINE_START.sub(r"\\\1", _MARKDOWN.sub(r"\\\1", text))


def item_card(item: WrittenItem) -> dict:
    parts = [item.body]
    if item.why_it_matters:
        parts.append(f"**Why it matters:** {item.why_it_matters}")
    quote, links, takes = _quote(item), _links(item), list(item.takes)
    while True:  # over the limit: drop reactions from the end, then the quote; never the summary
        extra = [x for x in (quote, _takes(takes)) if x]
        description = "\n\n".join([*parts, *extra, links])
        if len(description) <= DESCRIPTION_LIMIT or not (takes or quote):
            break
        if takes:
            takes.pop()
        else:
            quote = None
    footer = [item.section.capitalize(), item.type]
    if item.outside_list:
        footer.append("outside your list")
    if item.section == "important" and item.n_accounts >= 2:
        footer.append(f"{item.n_accounts} of your accounts")
    return {
        "title": _cut(item.title, TITLE_LIMIT),
        "url": item.link,
        "description": description.strip(),
        "color": COLORS[item.section],
        "footer": {"text": " · ".join(footer)},
    }


def _takes(takes) -> str | None:
    """Other people's reactions, one line each, linked to their post."""
    if not takes:
        return None
    lines = [f"• **@{escape(t.handle)}**: {escape(t.text)} ([post]({t.url}))" for t in takes]
    return "**Reactions**\n" + "\n".join(lines)


def low_cards(items: list[WrittenItem]) -> list[dict]:
    """One grey card titled Low; more cards if the list passes the description limit."""
    lines = [f"• [{_link_text(it.title)}]({it.link}): {_clause(it.body)}" for it in items]
    cards, current = [], []
    for line in lines:
        if current and len("\n".join([*current, line])) > DESCRIPTION_LIMIT:
            cards.append(current)
            current = []
        current.append(line)
    if current:
        cards.append(current)
    return [{"title": "Low", "description": "\n".join(c), "color": COLORS["low"]} for c in cards]


def size(card: dict) -> int:
    return (
        len(card.get("title", ""))
        + len(card.get("description", ""))
        + len((card.get("footer") or {}).get("text", ""))
    )


def _quote(item: WrittenItem) -> str:
    if not item.quote_text:
        return ""
    lines = [f"> **@{item.quote_handle}**"] if item.quote_handle else []
    lines += [f"> {line}" if line.strip() else ">" for line in escape(item.quote_text).splitlines()]
    return "\n".join(lines)


def _links(item: WrittenItem) -> str:
    """Source (if not the post itself), then the post, labelled as a thread when it is one."""
    out = [] if item.link == item.quote_url else [f"[Source]({item.link})"]
    post = item.quote_url or item.thread_link
    if post:
        label = "View thread" if item.thread_link else "View post"
        out.append(f"[{label}]({post})")
    return " · ".join(out)


def _link_text(title: str) -> str:
    return title.replace("[", "(").replace("]", ")")


def _clause(body: str) -> str:
    return body.strip().split("\n")[0].strip().rstrip(".") + "."


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
