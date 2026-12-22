"""Mechanical checks on writer output (section 3.2 and 7.6), and the source-only fallback.

A number not in the source posts, a body over its sentence ceiling, or a link that is not one
of the story's own links is a problem. Names are not checked mechanically.
"""

from __future__ import annotations

import re

_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}\b)")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"“(])")


def numbers(text: str) -> set[str]:
    return set(_NUMBER.findall(_THOUSANDS.sub("", text or "")))


def sentences(text: str) -> list[str]:
    text = (text or "").strip()
    return [s for s in _SENTENCE_END.split(text) if s] if text else []


def problems(item: dict, story: dict, max_sentences: int) -> list[str]:
    """What is wrong with one written item; empty when it passes."""
    source = " ".join(p["text"] + " " + " ".join(p["urls"]) for p in story["posts"])
    allowed = numbers(source)
    found = []
    written = " ".join(str(item.get(k) or "") for k in ("title", "body", "why_it_matters"))
    extra = sorted(numbers(written) - allowed, key=lambda n: float(n))
    if extra:
        found.append(f"numbers not in the posts: {', '.join(extra)}")
    n = len(sentences(item.get("body", "")))
    if n > max_sentences:
        found.append(f"body has {n} sentences, ceiling is {max_sentences}")
    links = {u for p in story["posts"] for u in [*p["urls"], p["url"]]}
    if story.get("primary_url"):
        links.add(story["primary_url"])
    if item.get("link") not in links:
        found.append(f"link {item.get('link')!r} is not one of the story's links")
    return found


def fallback(story: dict, max_sentences: int) -> dict:
    """An item built only from the lead post, for when the writer cannot produce a clean one."""
    lead = story["posts"][0]
    body = " ".join(sentences(lead["text"])[:max_sentences]) or lead["text"]
    words = lead["text"].split()
    title = " ".join(words[:8]) + ("…" if len(words) > 8 else "")
    return {
        "story_id": story["story_id"],
        "title": title,
        "type": "post",
        "body": body,
        "link": story.get("primary_url") or lead["url"],
        "why_it_matters": None,
        "merge_with": None,
    }
