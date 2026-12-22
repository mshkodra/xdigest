from datetime import UTC, datetime

import pytest

from xdigest.sources.fake import RecordedTransport
from xdigest.sources.x_api import RateLimited, XApiError, XApiSource

OK = {"x-rate-limit-remaining": "899"}


def source(routes):
    transport = RecordedTransport(routes)
    return XApiSource("test-token", transport, sleep=lambda s: None), transport


def test_resolve_users_returns_found_users_only():
    src, t = source({"/users/by": [(200, "users_by.json", OK)]})
    users = src.resolve_users(["@ada_ml", "kernel_kat", "no_such_user_zz"])
    assert [(u.user_id, u.handle) for u in users] == [("201", "ada_ml"), ("202", "Kernel_Kat")]
    assert t.requests[0][1] == {"usernames": "ada_ml,kernel_kat,no_such_user_zz"}


def test_resolve_users_batches_100_per_request():
    src, t = source({"/users/by": [(200, "users_by.json", OK)] * 3})
    src.resolve_users([f"user{i}" for i in range(250)])
    assert [len(p["usernames"].split(",")) for _, p in t.requests] == [100, 100, 50]


def test_first_fetch_sends_start_time_and_no_expansions():
    src, t = source({"/users/201/tweets": [(200, "user_tweets.json", OK)]})
    src.fetch_user_posts(
        "201", since_id=None, start_time=datetime(2026, 12, 18, tzinfo=UTC), limit=3
    )
    url, params = t.requests[0]
    assert url == "https://api.x.com/2/users/201/tweets"
    assert params["start_time"] == "2026-12-18T00:00:00Z" and "since_id" not in params
    assert params["max_results"] == 5  # endpoint minimum
    assert params["exclude"] == "replies,retweets"
    assert "note_tweet" in params["tweet.fields"] and "expansions" not in params


def test_later_fetch_sends_since_id_only():
    src, t = source({"/users/201/tweets": [(200, "user_tweets_empty.json", OK)]})
    result = src.fetch_user_posts("201", since_id="99", start_time=datetime.now(UTC), limit=10)
    params = t.requests[0][1]
    assert params["since_id"] == "99" and "start_time" not in params
    assert result.posts == [] and result.billed_units == 0 and not result.truncated


def test_posts_are_parsed_with_long_text_urls_mentions_and_quotes():
    src, _ = source({"/users/201/tweets": [(200, "user_tweets.json", OK)]})
    result = src.fetch_user_posts("201", since_id="1", start_time=None, limit=10)
    long_post, quote = result.posts
    assert result.billed_units == 2 and result.truncated  # meta.next_token present
    assert long_post.text.startswith("Long post with the full text")
    assert long_post.urls == [
        "https://arxiv.org/abs/2612.04512",
        "https://github.com/example-org/fastq",
    ]
    assert long_post.mentions == ["outside_olga"] and not long_post.is_quote
    assert long_post.created_at == "2026-12-18T20:00:00Z"
    assert quote.is_quote
    assert quote.urls == ["https://twitter.com/new_voice/status/1869999999999999999"]  # no photo
    assert src.rate_limit_remaining == 899


@pytest.mark.parametrize(
    ("status", "fixture", "match"),
    [
        (401, "error_401.json", "bearer token"),
        (402, "error_402.json", "credits"),
        (403, "error_401.json", "refused"),
    ],
)
def test_errors_carry_cause_and_fix(status, fixture, match):
    src, _ = source({"/users/by": [(status, fixture, {})]})
    with pytest.raises(XApiError, match=match) as e:
        src.resolve_users(["ada_ml"])
    assert e.value.fix


def test_429_is_rate_limited():
    src, _ = source({"/users/by": [(429, "error_429.json", {"x-rate-limit-reset": "1766300000"})]})
    with pytest.raises(RateLimited) as e:
        src.resolve_users(["ada_ml"])
    assert e.value.reset == "1766300000"


def test_server_error_and_network_error_retry_once():
    src, t = source({"/users/by": [(503, "error_429.json", {}), (200, "users_by.json", OK)]})
    assert len(src.resolve_users(["ada_ml"])) == 2 and len(t.requests) == 2
    src, _ = source({"/users/by": [(0, OSError("down"), {}), (0, OSError("down"), {})]})
    with pytest.raises(XApiError, match="could not reach"):
        src.resolve_users(["ada_ml"])
