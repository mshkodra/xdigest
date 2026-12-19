"""LLMClient: one JSON-in, JSON-out call. Callers validate the result against `schema`."""

from __future__ import annotations

from typing import Protocol

from xdigest.models import Usage


class LLMClient(Protocol):
    def complete_json(
        self, *, model: str, system: str, user: str, schema: dict
    ) -> tuple[dict, Usage]: ...
