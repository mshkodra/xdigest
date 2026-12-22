from dataclasses import replace

from xdigest.pipeline import cluster, fetch, score, threads
from xdigest.pipeline.runner import execute
from xdigest.sources.fake import RecordedTransport
from xdigest.sources.x_api import XApiSource


def _ready(ctx):
    cur = ctx.conn.execute(
        "INSERT INTO runs (kind, started_at, status) VALUES ('run', 'x', 'running')"
    )
    ctx.run_id = cur.lastrowid
    fetch.run(ctx)
    score.run(ctx)
    cluster.run(ctx)


def test_marked_thread_is_fetched_and_attached(ctx):
    _ready(ctx)
    threads.run(ctx)
    story = next(s for s in ctx.selected if s.story_key == "arxiv:2612.04512")
    assert "9020" in story.post_ids and story.thread_link == "https://x.com/ada_ml/status/9002"
    lane = ctx.conn.execute("SELECT lane FROM posts WHERE post_id = '9020'").fetchone()[0]
    assert lane == "thread" and ctx.stats["threads_fetched"] == 1
    assert ctx.services.source.calls.count(("fetch_thread", "9002")) == 1


def test_unmarked_lead_post_is_not_searched(ctx):
    _ready(ctx)
    ctx.conn.execute("UPDATE posts SET text = 'New paper, no marker.' WHERE post_id = '9002'")
    threads.run(ctx)
    assert ctx.stats["threads_fetched"] == 0


def test_skipped_at_budget_level_1(ctx):
    _ready(ctx)
    ctx.degrade_level = 1
    threads.run(ctx)
    assert ctx.stats["threads_skipped"] == "budget level 1"


def test_max_threads_per_run(ctx, settings):
    _ready(ctx)
    ctx.settings = replace(settings, threads=replace(settings.threads, max_threads=0))
    threads.run(ctx)
    assert ctx.stats["threads_fetched"] == 0


def test_thread_posts_are_not_scored(ctx):
    execute(ctx)
    row = ctx.conn.execute("SELECT COUNT(*) FROM scores WHERE post_id = '9020'").fetchone()
    assert row[0] == 0


def test_fake_source_excludes_replies_like_the_api(ctx):
    posts = ctx.services.source.fetch_user_posts("101", since_id=None, start_time=None, limit=50)
    assert "9020" not in {p.post_id for p in posts.posts}


def test_x_api_thread_search_params():
    t = RecordedTransport({"/tweets/search/recent": [(200, "user_tweets.json", {})]})
    src = XApiSource("tok", t, sleep=lambda s: None)
    result = src.fetch_thread("1870000000000000002", "ada_ml", limit=15)
    url, params = t.requests[0]
    assert url.endswith("/2/tweets/search/recent")
    assert params["query"] == "conversation_id:1870000000000000002 from:ada_ml"
    assert params["max_results"] == 15 and "author_id" in params["tweet.fields"]
    assert [p.post_id for p in result.posts] == ["1870000000000000002", "1870000000000000003"]
