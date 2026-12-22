"""PostSource (API lane) and SweepSource (search lane). Signatures are the contract."""

from __future__ import annotations

from datetime import date, datetime
from typing import Protocol

from xdigest.models import FetchResult, SweepResult, UserRef


class PostSource(Protocol):
    def resolve_users(self, handles: list[str]) -> list[UserRef]: ...

    def fetch_user_posts(
        self, user_id: str, *, since_id: str | None, start_time: datetime | None, limit: int
    ) -> FetchResult: ...

    def fetch_thread(
        self, conversation_id: str, author_handle: str, *, limit: int
    ) -> FetchResult: ...

    def fetch_post(self, post_id: str) -> FetchResult: ...

    def fetch_posts(self, post_ids: list[str]) -> FetchResult: ...


class SweepSource(Protocol):
    def sweep_handles(self, handles: list[str], *, since: date, until: date) -> SweepResult: ...

    def sweep_topic(self, prompt: str, *, since: date, until: date) -> SweepResult: ...
