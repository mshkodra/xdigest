"""Fixture-backed LLMClient. Dispatches on the schema title: 'scorer' or 'writer'."""

from __future__ import annotations

import json
from pathlib import Path

from xdigest import fixtures
from xdigest.models import Usage


class FakeLLM:
    """Scores from `llm_scores.json` (by post_id); items from `llm_writer.json` (by story_key).

    `malformed=True` returns output that fails schema validation, to test the failure path.
    """

    def __init__(self, directory: Path | None = None, *, malformed: bool = False):
        self.scores = fixtures.load("llm_scores.json", directory)
        self.writer = fixtures.load("llm_writer.json", directory)
        self.malformed = malformed
        self.calls: list[str] = []

    def complete_json(
        self, *, model: str, system: str, user: str, schema: dict
    ) -> tuple[dict, Usage]:
        task = schema.get("title", "")
        self.calls.append(task)
        usage = Usage(input_tokens=(len(system) + len(user)) // 4, output_tokens=200)
        if self.malformed:
            return {"unexpected": True}, usage
        payload = json.loads(user)
        if task == "scorer":
            return {"scores": [self._score(p["post_id"]) for p in payload["posts"]]}, usage
        if task == "writer":
            return {"items": [self._write(s) for s in payload["stories"]]}, usage
        raise ValueError(f"FakeLLM has no fixture for schema {task!r}")

    def _score(self, post_id: str) -> dict:
        default = {"relevance": 0, "category": "noise", "story_key": f"topic:post-{post_id}"}
        return {
            "post_id": post_id,
            "primary_url": None,
            "reason": "fixture",
            **default,
            **self.scores.get(post_id, {}),
        }

    def _write(self, story: dict) -> dict:
        found = self.writer.get(story["story_key"])
        if found:
            return {"story_id": story["story_id"], **found}
        first = story["posts"][0]
        return {
            "story_id": story["story_id"],
            "title": story["story_key"],
            "type": "post",
            "body": first["text"][:200],
            "link": story.get("primary_url") or first["url"],
        }
