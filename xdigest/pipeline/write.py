"""Produce item texts with the writer model (section 7.6).

Important stories get one call each; Medium and Low are batched. M2 adds the prompt, the
sentence ceilings and merges.
"""

from __future__ import annotations

import json

import jsonschema

from xdigest.errors import ConfigError, StepError
from xdigest.models import WrittenItem
from xdigest.pipeline.context import RunContext, SelectedStory, post_url, read_text

TYPES = ["paper", "release", "repo", "post"]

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
                    "thread_link": {"type": ["string", "null"]},
                    "merge_with": {"type": ["integer", "null"]},
                },
            },
        }
    },
}


def run(ctx: RunContext) -> None:
    if not ctx.selected:
        ctx.written = []
        return
    model = ctx.settings.models.writer
    if not model:
        raise ConfigError(
            "WRITER_MODEL",
            "is not set",
            "add WRITER_MODEL as a repository secret, or to .env for local runs",
        )
    system = read_text("prompts/writer.md")
    important = [s for s in ctx.selected if s.section == "important"]
    rest = [s for s in ctx.selected if s.section != "important"]
    batches = [[s] for s in important] + ([rest] if rest else [])

    written: dict[int, dict] = {}
    for batch in batches:
        payload = {"stories": [_story_payload(ctx, s) for s in batch]}
        out, usage = ctx.services.llm.complete_json(
            model=model, system=system, user=json.dumps(payload), schema=SCHEMA
        )
        ctx.spend_llm(model, usage)
        try:
            jsonschema.validate(out, SCHEMA)
        except jsonschema.ValidationError as e:
            raise StepError(
                "write",
                f"writer output did not match its schema ({e.message})",
                "check that WRITER_MODEL returns JSON, then re-run",
            ) from e
        written.update({item["story_id"]: item for item in out["items"]})

    items = []
    for s in ctx.selected:
        w = written.get(s.story_id)
        if w is None:
            raise StepError(
                "write",
                f"writer returned no item for story {s.story_key}",
                "re-run; if it repeats, check the writer prompt",
            )
        items.append(
            WrittenItem(
                story_id=s.story_id,
                section=s.section,
                title=w["title"],
                type=w["type"],
                body=w["body"],
                link=w["link"],
                score=s.score,
                why_it_matters=w.get("why_it_matters") if s.section == "important" else None,
                thread_link=w.get("thread_link") if s.section == "important" else None,
                n_accounts=s.n_accounts,
                outside_list=s.outside_list,
            )
        )
    ctx.written = items


def _story_payload(ctx: RunContext, story: SelectedStory) -> dict:
    marks = ",".join("?" * len(story.post_ids))
    rows = ctx.conn.execute(
        f"SELECT p.post_id, p.text, p.urls, a.handle FROM posts p "
        f"JOIN accounts a ON a.user_id = p.author_id WHERE p.post_id IN ({marks}) "
        f"ORDER BY p.post_id",
        story.post_ids,
    ).fetchall()
    return {
        "story_id": story.story_id,
        "story_key": story.story_key,
        "section": story.section,
        "primary_url": story.primary_url,
        "posts": [
            {
                "post_id": r["post_id"],
                "author": r["handle"],
                "text": r["text"],
                "urls": json.loads(r["urls"]),
                "url": post_url(r["handle"], r["post_id"]),
            }
            for r in rows
        ],
    }
