"""Fixture-backed fakes for PostSource and SweepSource. Never touch the network."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from xdigest import fixtures
from xdigest.db import parse_iso
from xdigest.http import Response
from xdigest.models import FetchResult, Post, SweepItem, SweepResult, Usage, UserRef


class FakePostSource:
    """Serves `accounts.json` and `posts.json`. Bills one unit per post returned, like X."""

    def __init__(self, directory: Path | None = None):
        self.accounts = fixtures.load("accounts.json", directory)
        self.posts = [Post(**p) for p in fixtures.load("posts.json", directory)]
        self.calls: list[tuple[str, str]] = []

    def resolve_users(self, handles: list[str]) -> list[UserRef]:
        self.calls.append(("resolve_users", ",".join(handles)))
        wanted = {h.lstrip("@").lower() for h in handles}
        return [
            UserRef(a["user_id"], a["handle"], a.get("display_name"))
            for a in self.accounts
            if a["handle"].lower() in wanted
        ]

    def fetch_user_posts(
        self, user_id: str, *, since_id: str | None, start_time: datetime | None, limit: int
    ) -> FetchResult:
        self.calls.append(("fetch_user_posts", user_id))
        posts = [p for p in self.posts if p.author_id == user_id and not _is_reply(p)]
        if since_id is not None:
            posts = [p for p in posts if int(p.post_id) > int(since_id)]
        elif start_time is not None:
            posts = [p for p in posts if parse_iso(p.created_at) >= start_time]
        posts.sort(key=lambda p: int(p.post_id), reverse=True)
        page = posts[:limit]
        return FetchResult(page, billed_units=len(page), truncated=len(posts) > limit)

    def fetch_thread(self, conversation_id: str, author_handle: str, *, limit: int) -> FetchResult:
        self.calls.append(("fetch_thread", conversation_id))
        posts = [p for p in self.posts if p.conversation_id == conversation_id][:limit]
        return FetchResult(posts, billed_units=len(posts), truncated=False)

    def fetch_posts(self, post_ids: list[str]) -> FetchResult:
        self.calls.append(("fetch_posts", ",".join(post_ids)))
        posts = [p for p in self.posts if p.post_id in set(post_ids)]
        handles = {a["user_id"]: a["handle"] for a in self.accounts}
        authors = {p.author_id: handles[p.author_id] for p in posts if p.author_id in handles}
        return FetchResult(posts, billed_units=len(posts), truncated=False, authors=authors)

    def fetch_post(self, post_id: str) -> FetchResult:
        self.calls.append(("fetch_post", post_id))
        posts = [p for p in self.posts if p.post_id == post_id]
        handles = {a["user_id"]: a["handle"] for a in self.accounts}
        authors = {p.author_id: handles[p.author_id] for p in posts if p.author_id in handles}
        return FetchResult(posts, billed_units=len(posts), truncated=False, authors=authors)


class FakeSweepSource:
    """Serves `sweep.json`: {"handles": [...items], "topic": [...items]}."""

    def __init__(self, directory: Path | None = None):
        self.data = fixtures.load("sweep.json", directory)
        self.calls: list[str] = []

    def sweep_handles(self, handles: list[str], *, since: date, until: date) -> SweepResult:
        self.calls.append("sweep_handles")
        wanted = {h.lower() for h in handles}
        items = [
            SweepItem(**i) for i in self.data["handles"] if i["author_handle"].lower() in wanted
        ]
        return SweepResult(items, Usage(tool_calls=1))

    def sweep_topic(self, prompt: str, *, since: date, until: date) -> SweepResult:
        self.calls.append("sweep_topic")
        return SweepResult([SweepItem(**i) for i in self.data["topic"]], Usage(tool_calls=1))


class RecordedTransport:
    """Serves recorded X API responses from `tests/fixtures/x_api/`, in order, per path suffix.

    `routes` maps a path suffix (e.g. "/users/by") to a list of (status, fixture name, headers).
    Every request is kept in `requests` so tests can assert on parameters.
    """

    def __init__(
        self, routes: dict[str, list[tuple[int, str, dict]]], directory: Path | None = None
    ):
        self.routes = {k: list(v) for k, v in routes.items()}
        self.directory = (directory or fixtures.fixtures_dir()) / "x_api"
        self.requests: list[tuple[str, dict]] = []

    def get(self, url: str, *, params: dict, headers: dict) -> Response:
        self.requests.append((url, dict(params)))
        for suffix, queue in self.routes.items():
            if url.endswith(suffix) and queue:
                status, name, extra = queue.pop(0)
                if isinstance(name, Exception):
                    raise name
                return Response(status, dict(extra), fixtures.load(name, self.directory))
        raise AssertionError(f"RecordedTransport has no response left for {url}")


def _is_reply(post: Post) -> bool:
    """Mirrors exclude=replies: a post inside someone's conversation, not its head."""
    return bool(post.conversation_id) and post.conversation_id != post.post_id
