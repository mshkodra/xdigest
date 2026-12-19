"""Real LLM provider client. Built in milestone M2."""

from __future__ import annotations

from xdigest.models import Usage


class ProviderLLMClient:
    def __init__(self, api_key: str):
        self._key = api_key

    def complete_json(
        self, *, model: str, system: str, user: str, schema: dict
    ) -> tuple[dict, Usage]:
        raise NotImplementedError("LLM scoring and writing are built in milestone M2")
