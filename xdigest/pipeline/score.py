"""Score every unscored post with the scorer model (section 7.3).

M0 scope: batching, schema validation, ledger rows. M2 adds the prompt, few-shot block and
the retry of dropped posts.
"""

from __future__ import annotations

import json

import jsonschema

from xdigest.db import iso
from xdigest.errors import ConfigError, StepError
from xdigest.pipeline.context import RunContext, read_text

CATEGORIES = ["release", "research", "tooling", "engineering", "industry", "opinion", "noise"]

SCHEMA = {
    "title": "scorer",
    "type": "object",
    "required": ["scores"],
    "properties": {
        "scores": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["post_id", "relevance", "category", "story_key"],
                "properties": {
                    "post_id": {"type": "string"},
                    "relevance": {"type": "integer", "minimum": 0, "maximum": 10},
                    "category": {"enum": CATEGORIES},
                    "story_key": {"type": "string", "minLength": 1},
                    "primary_url": {"type": ["string", "null"]},
                    "reason": {"type": ["string", "null"]},
                },
            },
        }
    },
}


def run(ctx: RunContext) -> None:
    model = ctx.settings.models.scorer
    rows = ctx.conn.execute(
        "SELECT p.post_id, p.text, p.urls, a.handle FROM posts p "
        "JOIN accounts a ON a.user_id = p.author_id "
        "LEFT JOIN scores s ON s.post_id = p.post_id WHERE s.post_id IS NULL ORDER BY p.post_id"
    ).fetchall()
    if not rows:
        ctx.stats["scored"] = 0
        return
    if not model:
        raise ConfigError(
            "SCORER_MODEL",
            "is not set",
            "add SCORER_MODEL as a repository secret, or to .env for local runs",
        )
    system = "\n\n".join(t for t in (read_text("prompts/scorer.md"), read_text("profile.md")) if t)
    size = ctx.settings.score.batch_size
    scored = 0
    for i in range(0, len(rows), size):
        batch = rows[i : i + size]
        payload = {
            "posts": [
                {
                    "post_id": r["post_id"],
                    "author": r["handle"],
                    "text": r["text"],
                    "urls": json.loads(r["urls"]),
                }
                for r in batch
            ]
        }
        out, usage = ctx.services.llm.complete_json(
            model=model, system=system, user=json.dumps(payload), schema=SCHEMA
        )
        ctx.spend_llm(model, usage)
        try:
            jsonschema.validate(out, SCHEMA)
        except jsonschema.ValidationError as e:
            raise StepError(
                "score",
                f"scorer output did not match its schema ({e.message})",
                "check that SCORER_MODEL returns JSON, then re-run",
            ) from e
        by_id = {s["post_id"]: s for s in out["scores"]}
        for r in batch:
            s = by_id.get(r["post_id"]) or {
                "relevance": 0,
                "category": "noise",
                "story_key": f"topic:post-{r['post_id']}",
                "reason": "scorer_dropped",
            }
            ctx.conn.execute(
                "INSERT OR IGNORE INTO scores (post_id, relevance, category, story_key, "
                "primary_url, reason, model, scored_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    r["post_id"],
                    s["relevance"],
                    s["category"],
                    s["story_key"],
                    s.get("primary_url"),
                    s.get("reason"),
                    model,
                    iso(ctx.now),
                ),
            )
            scored += 1
        ctx.conn.commit()
    ctx.stats["scored"] = scored
