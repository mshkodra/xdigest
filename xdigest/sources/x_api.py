"""Official X API v2, app-only bearer token. Built in milestone M1."""

from __future__ import annotations

from datetime import datetime

from xdigest.models import FetchResult, UserRef

_NOT_BUILT = "the X API lane is built in milestone M1"


class XApiSource:
    def __init__(self, bearer_token: str):
        self._token = bearer_token

    def resolve_users(self, handles: list[str]) -> list[UserRef]:
        raise NotImplementedError(_NOT_BUILT)

    def fetch_user_posts(
        self, user_id: str, *, since_id: str | None, start_time: datetime | None, limit: int
    ) -> FetchResult:
        raise NotImplementedError(_NOT_BUILT)

    def fetch_thread(self, conversation_id: str, author_handle: str, *, limit: int) -> FetchResult:
        raise NotImplementedError(_NOT_BUILT)

    def fetch_post(self, post_id: str) -> FetchResult:
        raise NotImplementedError(_NOT_BUILT)
