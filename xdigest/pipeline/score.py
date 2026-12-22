"""Score every unscored post with the scorer model (section 7.3).

M0 scope: batching, schema validation, ledger rows. M2 adds the prompt, few-shot block and
the retry of dropped posts.
"""

from __future__ import annotations

import json

import jsonschema

from xdigest.db import iso
from xdigest.errors import ConfigError, StepError
from xdigest.llm.providers import LLMRefusal
from xdigest.pipeline import fewshot
from xdigest.pipeline.context import RunContext, read_text
from xdigest.storykey import story_key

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
        "SELECT p.post_id, p.text, p.urls, p.refs, p.is_quote, p.conversation_id, "
        "COALESCE(a.handle, p.author_handle) AS handle "
        "FROM posts p "
        "LEFT JOIN accounts a ON a.user_id = p.author_id "
        "LEFT JOIN scores s ON s.post_id = p.post_id "
        "WHERE s.post_id IS NULL AND p.lane != 'thread' ORDER BY p.post_id"
    ).fetchall()
    ctx.stats["scored"] = 0
    if not rows:
        return
    if not model:
        raise ConfigError(
            "SCORER_MODEL",
            "is not set",
            "add SCORER_MODEL as a repository secret, or to .env for local runs",
        )
    parts = (
        read_text("prompts/scorer.md"),
        read_text("profile.md"),
        fewshot.block(ctx.conn, ctx.settings.score.fewshot_each),
    )
    system = "\n\n".join(t for t in parts if t)
    size = ctx.settings.score.batch_size
    retry_size = max(1, size // RETRY_DIVISOR)
    for i in range(0, len(rows), size):
        batch = rows[i : i + size]
        missing = _score_batch(ctx, model, system, batch, final=False)
        for j in range(0, len(missing), retry_size):
            _score_batch(ctx, model, system, missing[j : j + retry_size], final=True)


RETRY_DIVISOR = 4  # dropped posts are retried once, in batches a quarter of the size


def _score_batch(ctx: RunContext, model: str, system: str, batch: list, *, final: bool) -> list:
    """Score `batch`; return the posts the model left out. On the final try, store those at 0."""
    payload = {"posts": [_post(r) for r in batch]}
    by_id: dict[str, dict] = {}
    reason = "scorer_dropped"
    try:
        out, usage = ctx.services.llm.complete_json(
            model=model, system=system, user=json.dumps(payload), schema=SCHEMA
        )
        ctx.spend_llm(model, usage)
        try:
            jsonschema.validate(out, SCHEMA)
        except jsonschema.ValidationError as e:
            if final:
                raise StepError(
                    "score",
                    f"scorer output did not match its schema twice ({e.message})",
                    "check that SCORER_MODEL is a current model id, then re-run",
                ) from e
            return list(batch)
        by_id = {s["post_id"]: s for s in out["scores"]}
    except LLMRefusal:
        reason = "scorer_refused"
    missing = [r for r in batch if r["post_id"] not in by_id]
    for r in batch:
        s = by_id.get(r["post_id"])
        if s is None and not final:
            continue
        s = s or {
            "relevance": 0,
            "category": "noise",
            "story_key": "topic:unscored",
            "primary_url": None,
            "reason": reason,
        }
        key, primary = story_key(s.get("primary_url"), json.loads(r["urls"]), s["story_key"])
        ctx.conn.execute(
            "INSERT OR IGNORE INTO scores (post_id, relevance, category, story_key, "
            "primary_url, reason, model, scored_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                r["post_id"],
                s["relevance"],
                s["category"],
                key,
                primary,
                s.get("reason"),
                model,
                iso(ctx.now),
            ),
        )
        ctx.stats["scored"] += 1
    ctx.conn.commit()
    return [] if final else missing


def _post(r) -> dict:
    """What the scorer sees of a post: its text and links, plus what it quotes or answers."""
    out = {
        "post_id": r["post_id"],
        "author": r["handle"],
        "text": r["text"],
        "urls": json.loads(r["urls"]),
    }
    for ref in json.loads(r["refs"] or "[]"):
        out["quotes" if ref["type"] == "quoted" else "replies_to"] = ref["id"]
    if r["is_quote"] and "quotes" not in out:
        out["quotes"] = True
    if r["conversation_id"] and r["conversation_id"] != r["post_id"]:
        out["in_thread"] = r["conversation_id"]
    return out
