"""xAI Responses API with the `x_search` tool. Built in milestone M5."""

from __future__ import annotations

from datetime import date

from xdigest.models import SweepResult

_NOT_BUILT = "the xAI search sweep is built in milestone M5"


class XaiSweepSource:
    def __init__(self, api_key: str, model: str):
        self._key = api_key
        self._model = model

    def sweep_handles(self, handles: list[str], *, since: date, until: date) -> SweepResult:
        raise NotImplementedError(_NOT_BUILT)

    def sweep_topic(self, prompt: str, *, since: date, until: date) -> SweepResult:
        raise NotImplementedError(_NOT_BUILT)
