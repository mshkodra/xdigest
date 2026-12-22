"""Official X API v2 with an app-only bearer token (system overview section 7.1).

Read-only. No expansions (their billing is undocumented). Callers write the ledger rows from
`billed_units` and the number of users returned.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from datetime import datetime

from xdigest.db import iso
from xdigest.errors import XDigestError
from xdigest.http import Transport, UrllibTransport
from xdigest.models import FetchResult, Post, UserRef

BASE = "https://api.x.com/2"
TWEET_FIELDS = (
    "created_at,lang,conversation_id,entities,referenced_tweets,public_metrics,note_tweet"
)
ENDPOINT_MIN_RESULTS = 5  # /2/users/{id}/tweets rejects max_results below 5
ENDPOINT_MAX_RESULTS = 100
SEARCH_MIN_RESULTS = 10  # /2/tweets/search/recent rejects max_results below 10
USERS_PER_LOOKUP = 100  # /2/users/by accepts at most 100 usernames
_MEDIA_URL = re.compile(r"^https?://(?:x|twitter)\.com/[^/]+/status/\d+/(?:photo|video)/")


class XApiError(XDigestError):
    """A failed X API call, with the cause and one fix."""


class RateLimited(XApiError):
    def __init__(self, reset: str | None):
        super().__init__("X API rate limit reached (429)", "nothing; the next run continues")
        self.reset = reset


class XApiSource:
    def __init__(
        self,
        bearer_token: str,
        transport: Transport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._token = bearer_token
        self._transport = transport or UrllibTransport()
        self._sleep = sleep
        self.rate_limit_remaining: int | None = None

    def resolve_users(self, handles: list[str]) -> list[UserRef]:
        users: list[UserRef] = []
        names = [h.lstrip("@") for h in handles]
        for i in range(0, len(names), USERS_PER_LOOKUP):
            chunk = names[i : i + USERS_PER_LOOKUP]
            body = self._get("/users/by", {"usernames": ",".join(chunk)})
            users += [UserRef(u["id"], u["username"], u.get("name")) for u in body.get("data", [])]
        return users

    def fetch_user_posts(
        self, user_id: str, *, since_id: str | None, start_time: datetime | None, limit: int
    ) -> FetchResult:
        params = {
            "max_results": max(ENDPOINT_MIN_RESULTS, min(limit, ENDPOINT_MAX_RESULTS)),
            "exclude": "replies,retweets",
            "tweet.fields": TWEET_FIELDS,
        }
        if since_id:
            params["since_id"] = since_id
        elif start_time:
            params["start_time"] = iso(start_time)
        body = self._get(f"/users/{user_id}/tweets", params)
        posts = [parse_post(t, user_id) for t in body.get("data", [])]
        truncated = "next_token" in (body.get("meta") or {})
        return FetchResult(posts, billed_units=len(posts), truncated=truncated)

    def fetch_thread(self, conversation_id: str, author_handle: str, *, limit: int) -> FetchResult:
        """The author's own posts in a conversation, via recent search (last 7 days)."""
        params = {
            "query": f"conversation_id:{conversation_id} from:{author_handle}",
            "max_results": max(SEARCH_MIN_RESULTS, min(limit, ENDPOINT_MAX_RESULTS)),
            "tweet.fields": TWEET_FIELDS + ",author_id",
        }
        body = self._get("/tweets/search/recent", params)
        posts = [parse_post(t, t.get("author_id", "")) for t in body.get("data", [])]
        posts.sort(key=lambda p: int(p.post_id))
        truncated = "next_token" in (body.get("meta") or {})
        return FetchResult(posts[:limit], billed_units=len(posts), truncated=truncated)

    def fetch_posts(self, post_ids: list[str]) -> FetchResult:
        """Posts by id with their authors' handles, 100 per call. Billed as post plus user reads."""
        posts, authors = [], {}
        params = {
            "tweet.fields": TWEET_FIELDS + ",author_id",
            "expansions": "author_id",
            "user.fields": "username",
        }
        for i in range(0, len(post_ids), USERS_PER_LOOKUP):
            body = self._get("/tweets", {**params, "ids": ",".join(post_ids[i : i + 100])})
            posts += [parse_post(t, t.get("author_id", "")) for t in body.get("data", [])]
            authors.update(
                {u["id"]: u["username"] for u in (body.get("includes") or {}).get("users", [])}
            )
        return FetchResult(posts, billed_units=len(posts), truncated=False, authors=authors)

    def fetch_post(self, post_id: str) -> FetchResult:
        """One post with its author's handle. Billed as one post read and one user read."""
        params = {
            "tweet.fields": TWEET_FIELDS + ",author_id",
            "expansions": "author_id",
            "user.fields": "username",
        }
        try:
            body = self._get(f"/tweets/{post_id}", params)
        except XApiError as e:
            if "404" in e.cause:
                return FetchResult([], billed_units=0, truncated=False)
            raise
        t = body.get("data")
        if not t:  # deleted or protected: X answers 200 with only `errors`
            return FetchResult([], billed_units=0, truncated=False)
        users = {u["id"]: u["username"] for u in (body.get("includes") or {}).get("users", [])}
        return FetchResult(
            [parse_post(t, t.get("author_id", ""))], billed_units=1, truncated=False, authors=users
        )

    def _get(self, path: str, params: dict) -> dict:
        headers = {"Authorization": f"Bearer {self._token}", "User-Agent": "xdigest"}
        for attempt in (1, 2):
            try:
                r = self._transport.get(BASE + path, params=params, headers=headers)
            except OSError as e:
                if attempt == 1:
                    self._sleep(2)
                    continue
                raise XApiError(f"could not reach the X API ({e})", "re-run the job later") from e
            remaining = r.headers.get("x-rate-limit-remaining")
            self.rate_limit_remaining = int(remaining) if remaining is not None else None
            if r.status == 200:
                return r.body or {}
            if r.status >= 500 and attempt == 1:
                self._sleep(2)
                continue
            raise _error(r.status, r.body, r.headers)
        raise AssertionError("unreachable")


def _error(status: int, body, headers: dict) -> XApiError:
    detail = ""
    if isinstance(body, dict):
        detail = body.get("detail") or body.get("title") or ""
    suffix = f": {detail}" if detail else ""
    if status == 401:
        return XApiError(
            f"X API rejected the bearer token (401{suffix})",
            "regenerate the bearer token in the X Developer Console and update "
            "the X_BEARER_TOKEN secret",
        )
    if status == 402:
        return XApiError(
            f"X API credits are used up (402{suffix})", "buy credits in the X Developer Console"
        )
    if status == 403:
        return XApiError(
            f"X API refused the request (403{suffix})",
            "check the app's access in the X Developer Console",
        )
    if status == 429:
        return RateLimited(headers.get("x-rate-limit-reset"))
    return XApiError(f"X API returned {status}{suffix}", "re-run the job later")


def parse_post(t: dict, author_id: str) -> Post:
    """One API post object to a Post. Long posts carry their full text in `note_tweet`."""
    note = t.get("note_tweet") or {}
    entities = [t.get("entities") or {}, note.get("entities") or {}]
    urls: list[str] = []
    mentions: list[str] = []
    for ent in entities:
        for u in ent.get("urls", []):
            url = u.get("unwound_url") or u.get("expanded_url") or u.get("url")
            if url and not _MEDIA_URL.match(url) and url not in urls:
                urls.append(url)
        for m in ent.get("mentions", []):
            if m.get("username") and m["username"] not in mentions:
                mentions.append(m["username"])
    refs = t.get("referenced_tweets") or []
    return Post(
        post_id=t["id"],
        author_id=t.get("author_id", author_id),
        created_at=t["created_at"].replace(".000Z", "Z"),
        text=note.get("text") or t["text"],
        lang=t.get("lang"),
        conversation_id=t.get("conversation_id"),
        is_quote=any(r.get("type") == "quoted" for r in refs),
        urls=urls,
        mentions=mentions,
        metrics=t.get("public_metrics"),
        refs=[
            {"type": r["type"], "id": r["id"]}
            for r in refs
            if r.get("type") in ("quoted", "replied_to") and r.get("id")
        ],
    )
