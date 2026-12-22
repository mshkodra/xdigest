import pytest

from xdigest.llm.fake import FakeLLM
from xdigest.llm.providers import LLMRefusal
from xdigest.pipeline import fetch, fewshot, score
from xdigest.storykey import key_for_url, normalize_url, story_key, topic_key


@pytest.mark.parametrize(
    ("url", "key"),
    [
        ("https://arxiv.org/abs/2612.04512v3", "arxiv:2612.04512"),
        ("https://arxiv.org/pdf/2612.04512", "arxiv:2612.04512"),
        ("https://github.com/Example-Org/FastQ/tree/main", "github:example-org/fastq"),
        ("https://www.Blog.example/post/?utm_source=x&id=4#top", "url:blog.example/post?id=4"),
    ],
)
def test_keys_from_urls(url, key):
    assert key_for_url(url) == key


def test_story_key_prefers_links_outside_x_and_ignores_invented_urls():
    urls = ["https://x.com/a/status/1", "https://github.com/o/r"]
    assert story_key(None, urls, "topic:x") == ("github:o/r", "https://github.com/o/r")
    assert story_key("https://made.up/", urls, "topic:x")[0] == "github:o/r"
    assert story_key(None, [], "Topic: Northwind Atlas 2 Release!") == (
        "topic:northwind-atlas-2-release",
        None,
    )
    assert topic_key("a b c d e f g") == "topic:a-b-c-d-e"
    assert normalize_url("https://WWW.x.com/a/") == "x.com/a"


class DropsFirst(FakeLLM):
    """Leaves one post out of its first answer, like a real model occasionally does."""

    def __init__(self, drop, **kw):
        super().__init__(**kw)
        self.drop, self.sizes = drop, []

    def complete_json(self, *, model, system, user, schema):
        import json

        ids = [p["post_id"] for p in json.loads(user)["posts"]]
        self.sizes.append(len(ids))
        out, usage = super().complete_json(model=model, system=system, user=user, schema=schema)
        if len(self.sizes) == 1:
            out["scores"] = [s for s in out["scores"] if s["post_id"] not in self.drop]
        return out, usage


def _scores(ctx):
    return {
        r[0]: (r[1], r[2])
        for r in ctx.conn.execute("SELECT post_id, relevance, reason FROM scores")
    }


def test_dropped_post_is_retried_once_in_a_smaller_batch(ctx):
    fetch.run(ctx)
    ctx.services.llm = DropsFirst({"9005"})
    score.run(ctx)
    assert ctx.services.llm.sizes == [11, 1]
    assert _scores(ctx)["9005"][0] == 8  # the retry scored it


def test_post_dropped_twice_scores_zero(ctx):
    class AlwaysDrops(DropsFirst):
        def complete_json(self, **kw):
            out, usage = super().complete_json(**kw)
            out["scores"] = [s for s in out["scores"] if s["post_id"] != "9005"]
            return out, usage

    fetch.run(ctx)
    ctx.services.llm = AlwaysDrops(set())
    score.run(ctx)
    assert _scores(ctx)["9005"] == (0, "scorer_dropped")


def test_refused_batch_scores_zero_without_failing(ctx):
    class Refuses(FakeLLM):
        def complete_json(self, **kw):
            raise LLMRefusal("cyber")

    fetch.run(ctx)
    ctx.services.llm = Refuses()
    score.run(ctx)
    assert set(_scores(ctx).values()) == {(0, "scorer_refused")}


def test_scores_record_ledger_rows_and_computed_keys(ctx):
    fetch.run(ctx)
    score.run(ctx)
    keys = dict(ctx.conn.execute("SELECT post_id, story_key FROM scores"))
    assert keys["9002"] == keys["9003"] == "arxiv:2612.04512"
    assert keys["9011"] == "topic:hiring-research-engineer"
    n = ctx.conn.execute("SELECT COUNT(*) FROM spend_ledger WHERE provider = 'llm'").fetchone()[0]
    assert n == 2  # tokens_in and tokens_out for one call


def test_fewshot_block_lists_recent_feedback(ctx):
    from xdigest.pipeline.runner import execute

    assert fewshot.block(ctx.conn, 15) == ""
    execute(ctx)
    items = ctx.conn.execute("SELECT item_id FROM digest_items ORDER BY rank").fetchall()
    ctx.conn.execute(
        "INSERT INTO feedback (item_id, value, created_at) VALUES (?, 1, 'x')", (items[0][0],)
    )
    ctx.conn.execute(
        "INSERT INTO feedback (item_id, value, created_at) VALUES (?, -1, 'x')", (items[1][0],)
    )
    text = fewshot.block(ctx.conn, 15)
    assert "marked useful (👍)" in text and "not useful (👎)" in text
