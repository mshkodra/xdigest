"""Produce item texts with the writer model (section 7.6).

Important stories get one call each, so each gets its full source; Medium and Low are batched.
Every item is checked (`write_checks`): numbers must come from the posts, bodies must fit their
sentence ceiling, links must be the story's own. A failing item is retried once with the
problems listed; if it fails again it is built from the lead post alone.
"""

from __future__ import annotations

import json

import jsonschema

from xdigest.errors import ConfigError
from xdigest.llm.providers import LLMRefusal
from xdigest.models import WrittenItem
from xdigest.pipeline.context import RunContext, SelectedStory, read_text
from xdigest.pipeline.write_checks import fallback, problems
from xdigest.pipeline.write_payload import max_sentences, story_payload
from xdigest.pipeline.write_reactions import kept_reactions

TYPES = ["paper", "release", "repo", "post"]
SECTION_RANK = {"important": 0, "medium": 1, "low": 2}

SCHEMA = {
    "title": "writer",
    "type": "object",
    "required": ["items"],
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["story_id", "title", "type", "body", "link"],
                "properties": {
                    "story_id": {"type": "integer"},
                    "title": {"type": "string", "minLength": 1},
                    "type": {"enum": TYPES},
                    "body": {"type": "string", "minLength": 1},
                    "link": {"type": "string", "pattern": "^https?://"},
                    "why_it_matters": {"type": ["string", "null"]},
                    "merge_with": {"type": ["integer", "null"]},
                    "reactions": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["post_id", "summary"],
                            "properties": {
                                "post_id": {"type": "string"},
                                "summary": {"type": "string", "minLength": 1},
                            },
                        },
                    },
                },
            },
        }
    },
}


def run(ctx: RunContext) -> None:
    ctx.written = []
    ctx.stats.update(writer_retries=0, writer_fallbacks=0, merges=0)
    if not ctx.selected:
        return
    model = ctx.settings.models.writer
    if not model:
        raise ConfigError(
            "WRITER_MODEL",
            "is not set",
            "add WRITER_MODEL as a repository secret, or to .env for local runs",
        )
    system = read_text("prompts/writer.md")
    stories = {s.story_id: story_payload(ctx, s) for s in ctx.selected}
    important = [s for s in ctx.selected if s.section == "important"]
    rest = [s for s in ctx.selected if s.section != "important"]
    size = ctx.settings.digest.writer_batch_size
    batches = [[s] for s in important] + [rest[i : i + size] for i in range(0, len(rest), size)]

    results: dict[int, dict] = {}
    for batch in batches:
        results.update(_call(ctx, model, system, [stories[s.story_id] for s in batch]))

    for s in ctx.selected:
        story, ceiling = stories[s.story_id], max_sentences(ctx, s.section)
        item = results.get(s.story_id)
        issues = ["no item was returned"] if item is None else problems(item, story, ceiling)
        if not issues:
            continue
        ctx.stats["writer_retries"] += 1
        note = "Second attempt. Fix these problems: " + "; ".join(issues) + "."
        item = _call(ctx, model, system, [story], note).get(s.story_id)
        if item is None or problems(item, story, ceiling):
            item = fallback(story, ceiling)
            ctx.stats["writer_fallbacks"] += 1
        results[s.story_id] = item

    _apply_merges(ctx, results)
    limit = ctx.settings.digest.quote_chars
    ctx.written = []
    for s in ctx.selected:
        story, w = stories[s.story_id], results[s.story_id]
        item = _written(s, w, story["posts"][0], limit)
        item.takes = kept_reactions(w, story)
        ctx.stats["reactions"] = ctx.stats.get("reactions", 0) + len(item.takes)
        ctx.written.append(item)


def _call(ctx: RunContext, model: str, system: str, stories: list[dict], note: str = "") -> dict:
    """One writer call. Refused or malformed output counts as no items, so they are retried."""
    payload: dict = {"stories": stories}
    if note:
        payload["note"] = note
    try:
        out, usage = ctx.services.llm.complete_json(
            model=model, system=system, user=json.dumps(payload), schema=SCHEMA
        )
    except LLMRefusal:
        return {}
    ctx.spend_llm(model, usage)
    try:
        jsonschema.validate(out, SCHEMA)
    except jsonschema.ValidationError:
        return {}
    wanted = {s["story_id"] for s in stories}
    return {i["story_id"]: i for i in out["items"] if i["story_id"] in wanted}


def _apply_merges(ctx: RunContext, results: dict[int, dict]) -> None:
    """Fold a story into the one the writer named, in `story_posts` and in post story keys."""
    by_id = {s.story_id: s for s in ctx.selected}
    for source_id, item in list(results.items()):
        target_id = item.get("merge_with")
        source, target = by_id.get(source_id), by_id.get(target_id)
        if source is None or target is None or source is target:
            continue
        marks = ",".join("?" * len(source.post_ids))
        ctx.conn.executemany(
            "INSERT OR IGNORE INTO story_posts (story_id, post_id) VALUES (?, ?)",
            [(target_id, pid) for pid in source.post_ids],
        )
        ctx.conn.execute("DELETE FROM story_posts WHERE story_id = ?", (source_id,))
        ctx.conn.execute(
            f"UPDATE scores SET story_key = ? WHERE post_id IN ({marks})",
            [target.story_key, *source.post_ids],
        )
        if SECTION_RANK[source.section] < SECTION_RANK[target.section]:
            target.section = source.section
        target.score = max(target.score, source.score)
        target.post_ids = sorted(set(target.post_ids) | set(source.post_ids), key=int)
        target.n_accounts = max(target.n_accounts, source.n_accounts)
        target.outside_list = target.outside_list and source.outside_list
        del by_id[source_id]
        ctx.stats["merges"] += 1
    ctx.conn.commit()
    ctx.selected = [s for s in ctx.selected if s.story_id in by_id]


def _written(s: SelectedStory, w: dict, lead: dict, limit: int) -> WrittenItem:
    important = s.section == "important"
    return WrittenItem(
        story_id=s.story_id,
        section=s.section,
        title=w["title"],
        type=w["type"],
        body=w["body"],
        link=w["link"],
        score=s.score,
        why_it_matters=w.get("why_it_matters") if important else None,
        thread_link=s.thread_link if important else None,
        n_accounts=s.n_accounts,
        outside_list=s.outside_list,
        quote_handle=lead["author"],
        quote_text=shorten(lead["text"], limit),
        quote_url=lead["url"],
    )


def shorten(text: str, limit: int) -> str:
    """At most `limit` characters, cut at a word boundary and marked with …"""
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
