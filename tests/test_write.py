import json

import pytest

from xdigest import fixtures
from xdigest.llm.fake import FakeLLM
from xdigest.llm.providers import LLMRefusal
from xdigest.pipeline import cluster, fetch, score, threads, write
from xdigest.pipeline.write_checks import numbers, problems, sentences

ATLAS = "url:northwind.example/blog/atlas-2"
FASTQ = "github:example-org/fastq"
POSTMORTEM = "url:status.linkwave.example/postmortems/2026-12-16"


def _ready(ctx):
    cur = ctx.conn.execute(
        "INSERT INTO runs (kind, started_at, status) VALUES ('run', 'x', 'running')"
    )
    ctx.run_id = cur.lastrowid
    for step in (fetch, score, cluster, threads):
        step.run(ctx)


class Scripted(FakeLLM):
    """Writer outputs from fixtures, with per-story overrides for the first N calls."""

    def __init__(self, overrides=None, times=1, **kw):
        super().__init__(**kw)
        self.overrides, self.times, self.batches = overrides or {}, times, []
        self.seen: dict[str, int] = {}

    def complete_json(self, *, model, system, user, schema):
        out, usage = super().complete_json(model=model, system=system, user=user, schema=schema)
        if schema["title"] != "writer":
            return out, usage
        stories = json.loads(user)["stories"]
        self.batches.append([s["story_key"] for s in stories])
        for item, story in zip(out["items"], stories, strict=True):
            key = story["story_key"]
            self.seen[key] = self.seen.get(key, 0) + 1
            if key in self.overrides and self.seen[key] <= self.times:
                item.update(self.overrides[key])
        return out, usage


def _item(ctx, key):
    sid = ctx.conn.execute("SELECT story_id FROM stories WHERE story_key = ?", (key,)).fetchone()[0]
    return next(i for i in ctx.written if i.story_id == sid)


def test_important_one_call_each_rest_batched(ctx):
    _ready(ctx)
    ctx.services.llm = llm = Scripted()
    write.run(ctx)
    assert [len(b) for b in llm.batches] == [1, 1, 4]
    assert ctx.stats["writer_retries"] == 0 and len(ctx.written) == 6


def test_unsupported_number_is_retried_then_accepted(ctx):
    _ready(ctx)
    ctx.services.llm = Scripted({ATLAS: {"body": "Atlas-2 costs 0.35 USD per million input."}})
    write.run(ctx)
    assert ctx.stats["writer_retries"] == 1 and ctx.stats["writer_fallbacks"] == 0
    assert "0.40 USD" in _item(ctx, ATLAS).body


def test_twice_bad_item_falls_back_to_the_source_post(ctx):
    _ready(ctx)
    bad = {"link": "https://invented.example/x"}
    ctx.services.llm = Scripted({FASTQ: bad}, times=2)
    write.run(ctx)
    item = _item(ctx, FASTQ)
    assert ctx.stats["writer_fallbacks"] == 1
    assert item.link == "https://github.com/example-org/fastq"
    assert item.body.startswith("fastq 1.0 is out")


def test_sentence_ceiling_is_enforced(ctx):
    _ready(ctx)
    long_body = "Rust job queue. It runs on Postgres. It reports 48k jobs/s."
    ctx.services.llm = Scripted({FASTQ: {"body": long_body}}, times=2)
    write.run(ctx)
    assert ctx.stats["writer_fallbacks"] == 1
    assert len(sentences(_item(ctx, FASTQ).body)) <= ctx.settings.digest.medium_max_sentences


def test_refusal_falls_back_without_failing(ctx):
    _ready(ctx)

    class Refuses(FakeLLM):
        def complete_json(self, *, schema, **kw):
            if schema["title"] == "writer":
                raise LLMRefusal("cyber")
            return super().complete_json(schema=schema, **kw)

    ctx.services.llm = Refuses()
    write.run(ctx)
    assert ctx.stats["writer_fallbacks"] == 6 and len(ctx.written) == 6


def test_merge_is_written_back(ctx):
    _ready(ctx)
    target = ctx.conn.execute(
        "SELECT story_id FROM stories WHERE story_key = ?", (FASTQ,)
    ).fetchone()[0]
    ctx.services.llm = Scripted({POSTMORTEM: {"merge_with": target}})
    write.run(ctx)
    assert ctx.stats["merges"] == 1 and len(ctx.written) == 5
    keys = dict(ctx.conn.execute("SELECT post_id, story_key FROM scores"))
    assert keys["9008"] == FASTQ
    posts = {
        r[0]
        for r in ctx.conn.execute("SELECT post_id FROM story_posts WHERE story_id = ?", (target,))
    }
    assert {"9006", "9007", "9008"} <= posts


def test_problems_report_each_rule():
    story = {
        "primary_url": None,
        "posts": [
            {"text": "Up 3.1x on 7B.", "urls": ["https://a.example"], "url": "https://x.com/u/1"}
        ],
    }
    ok = {"title": "T", "body": "Up 3.1x on 7B.", "link": "https://a.example"}
    assert problems(ok, story, 2) == []
    bad = {"title": "T", "body": "About 3x. On 8B. Huge.", "link": "https://b.example"}
    found = problems(bad, story, 2)
    assert any("3, 8" in p for p in found) and any("3 sentences" in p for p in found)
    assert any("not one of the story's links" in p for p in found)


def test_fixture_writer_numbers_all_come_from_source_posts():
    source = numbers(
        " ".join(p["text"] + " " + " ".join(p["urls"]) for p in fixtures.load("posts.json"))
    )
    for item in fixtures.load("llm_writer.json").values():
        text = " ".join(str(item.get(k) or "") for k in ("title", "body", "why_it_matters"))
        assert numbers(text) <= source, item["title"]


@pytest.mark.parametrize(
    ("text", "n"), [("One. Two.", 2), ("0.4-point drop vs 7B.", 1), ("", 0), ("A? B! C.", 3)]
)
def test_sentence_split(text, n):
    assert len(sentences(text)) == n
