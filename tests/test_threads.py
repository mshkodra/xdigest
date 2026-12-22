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


def _context_story(ctx):
    """A Medium story whose post is a reply inside someone's conversation, head not stored."""
    from xdigest.models import Post

    head = Post(
        "9030",
        "999",
        "2026-12-18T09:00:00Z",
        "Article claims Northwind's compiler slows ML training.",
        conversation_id="9030",
        refs=[{"type": "quoted", "id": "9029"}],
    )
    quoted = Post("9029", "998", "2026-12-18T08:00:00Z", "The original claim, quoted.")
    ctx.services.source.posts += [head, quoted]
    ctx.services.source.accounts += [
        {"user_id": "999", "handle": "critic_cam"},
        {"user_id": "998", "handle": "origin_ola"},
    ]
    _ready(ctx)
    ctx.conn.execute("UPDATE posts SET conversation_id = '9030' WHERE post_id = '9006'")
    return next(s for s in ctx.selected if "9006" in s.post_ids)


def test_context_fetches_thread_head_and_what_it_quotes(ctx):
    story = _context_story(ctx)
    threads.run(ctx)
    assert {"9030", "9029"} <= set(story.post_ids)
    rows = dict(
        ctx.conn.execute(
            "SELECT post_id, lane || ':' || author_handle FROM posts "
            "WHERE post_id IN ('9029','9030')"
        )
    )
    assert rows == {"9030": "thread:critic_cam", "9029": "thread:origin_ola"}
    assert ctx.stats["context_posts"] == 2
    calls = [set(c[1].split(",")) for c in ctx.services.source.calls if c[0] == "fetch_posts"]
    assert calls == [{"9030", "8800"}, {"9029"}]  # 9007 in the same story quotes 8800
    scored = ctx.conn.execute("SELECT COUNT(*) FROM scores WHERE post_id IN ('9029','9030')")
    assert scored.fetchone()[0] == 0


def test_context_respects_the_cap_and_remembers_missing_posts(ctx, settings):
    story = _context_story(ctx)
    ctx.services.source.posts = [p for p in ctx.services.source.posts if p.post_id != "9030"]
    threads.run(ctx)
    assert "9030" not in story.post_ids
    threads.run(ctx)  # not asked for again
    calls = [set(c[1].split(",")) for c in ctx.services.source.calls if c[0] == "fetch_posts"]
    assert calls == [{"9030", "8800"}]
    ctx.settings = replace(settings, threads=replace(settings.threads, max_context_posts=0))
    assert ctx.settings.threads.max_context_posts == 0


def test_writer_sees_roles_in_time_order(ctx):
    from xdigest.pipeline import write_payload

    story = _context_story(ctx)
    threads.run(ctx)
    posts = write_payload.story_payload(ctx, story)["posts"]
    assert posts[0]["role"] == "source" and posts[0]["post_id"] == "9006"
    roles = {p["post_id"]: p["role"] for p in posts}
    assert roles["9030"] == "context" and roles["9029"] == "context"
    assert posts[0]["in_thread"] == "9030"
    head = next(p for p in posts if p["post_id"] == "9030")
    assert head["quotes"] == "9029" and head["author"] == "critic_cam"


def test_one_author_thread_is_one_story(ctx):
    _ready(ctx)
    ctx.conn.execute("UPDATE posts SET conversation_id = '9006' WHERE post_id IN ('9006','9009')")
    ctx.conn.execute("UPDATE posts SET author_id = '102' WHERE post_id = '9009'")
    cluster.run(ctx)
    story = next(s for s in ctx.selected if "9006" in s.post_ids)
    assert "9009" in story.post_ids
    keys = {
        r[0]
        for r in ctx.conn.execute("SELECT story_key FROM scores WHERE post_id IN ('9006', '9009')")
    }
    assert len(keys) == 1


def test_x_api_batch_lookup_returns_refs_and_authors():
    t = RecordedTransport({"/2/tweets": [(200, "tweets_lookup.json", {})]})
    src = XApiSource("tok", t, sleep=lambda s: None)
    result = src.fetch_posts(["1870000000000000050"])
    url, params = t.requests[0]
    assert params["ids"] == "1870000000000000050" and params["expansions"] == "author_id"
    (post,) = result.posts
    assert post.refs == [{"type": "quoted", "id": "1870000000000000049"}]
    assert result.authors == {"2244994945": "critic_cam"}


def test_quote_of_an_i_status_url_names_no_account():
    from xdigest.pipeline.fetch import quoted_handle

    assert quoted_handle(["https://twitter.com/i/status/123"]) is None
    assert quoted_handle(["https://x.com/kernel_kat/status/123"]) == "kernel_kat"
