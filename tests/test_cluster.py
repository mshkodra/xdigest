import math
from dataclasses import replace
from datetime import timedelta

import pytest

from xdigest.db import iso
from xdigest.pipeline import cluster

# Fixture account ids: 101-105 core, 106 probation, 107 grok, 108 bench.
AUTHORS = ["101", "102", "103", "104", "105", "106"]


@pytest.fixture
def run(ctx):
    def start():
        cur = ctx.conn.execute(
            "INSERT INTO runs (kind, started_at, status) VALUES ('run', ?, 'running')",
            (iso(ctx.now),),
        )
        ctx.run_id = cur.lastrowid
        return ctx.run_id

    start()
    ctx.start_run = start
    return ctx


_n = iter(range(50000, 99999))


def post(ctx, key, relevance, author="101", *, hours_ago=1, run_id=None):
    pid = str(next(_n))
    when = iso(ctx.now - timedelta(hours=hours_ago))
    ctx.conn.execute(
        "INSERT INTO posts (post_id, author_id, created_at, text, lane, run_id, fetched_at) "
        "VALUES (?, ?, ?, 't', 'api', ?, ?)",
        (pid, author, when, run_id or ctx.run_id, iso(ctx.now)),
    )
    ctx.conn.execute(
        "INSERT INTO scores (post_id, relevance, category, story_key, model, scored_at) "
        "VALUES (?, ?, 'research', ?, 'm', ?)",
        (pid, relevance, key, iso(ctx.now)),
    )
    return pid


def sections(ctx):
    return {s.story_key: s.section for s in ctx.selected}


def deliver(ctx):
    cur = ctx.conn.execute(
        "INSERT INTO digests (run_id, sent_at) VALUES (?, ?)", (ctx.run_id, iso(ctx.now))
    )
    for rank, s in enumerate(ctx.selected):
        ctx.conn.execute(
            "INSERT INTO digest_items (digest_id, story_id, section, rank, score, body) "
            "VALUES (?, ?, ?, ?, ?, 'b')",
            (cur.lastrowid, s.story_id, s.section, rank, s.score),
        )


@pytest.mark.parametrize(
    ("relevance", "section"),
    [
        (10, "important"),
        (8, "important"),
        (7, "medium"),
        (6, "medium"),
        (5, "low"),
        (4, "low"),
        (3, None),
    ],
)
def test_section_boundaries(run, relevance, section):
    post(run, "topic:a", relevance)
    cluster.run(run)
    assert sections(run).get("topic:a") == section


def test_score_adds_author_bonus_and_orders_within_section(run):
    post(run, "topic:solo", 7)
    for a in AUTHORS[:3]:
        post(run, "topic:crowd", 6, a)
    cluster.run(run)
    by_key = {s.story_key: s for s in run.selected}
    assert by_key["topic:crowd"].score == pytest.approx(6 + 1.5 * math.log(3))
    assert [s.story_key for s in run.selected] == ["topic:crowd", "topic:solo"]
    assert by_key["topic:crowd"].n_accounts == 3


def test_four_tracked_authors_in_one_run_is_breaking(run):
    for a in AUTHORS[:4]:
        post(run, "topic:big", 5, a)
    cluster.run(run)
    assert sections(run)["topic:big"] == "important"


def test_authors_from_an_earlier_run_do_not_make_it_breaking(run):
    earlier = run.run_id
    run.start_run()
    for a in AUTHORS[:2]:
        post(run, "topic:big", 5, a, run_id=earlier)
    for a in AUTHORS[2:4]:
        post(run, "topic:big", 5, a)
    cluster.run(run)
    assert sections(run)["topic:big"] == "low"


def test_low_is_capped_but_important_and_medium_are_not(run, settings):
    run.settings = replace(settings, digest=replace(settings.digest, low_max=2))
    for i in range(30):
        post(run, f"topic:imp-{i}", 9)
    for i in range(5):
        post(run, f"topic:low-{i}", 4 + (i % 2))
    cluster.run(run)
    counts = [s.section for s in run.selected]
    assert counts.count("important") == 30 and counts.count("low") == 2
    assert run.stats["low_cut"] == 3


def test_posts_outside_the_window_are_ignored(run):
    post(run, "topic:old", 9, hours_ago=37)
    cluster.run(run)
    assert "topic:old" not in sections(run)


def test_no_repeat_in_the_next_run(run, now):
    post(run, "topic:a", 9)
    post(run, "topic:a", 9, "102")
    cluster.run(run)
    deliver(run)
    run.now = now + timedelta(hours=10)
    run.start_run()
    post(run, "topic:a", 9, "103")  # 2 authors to 3: not doubled
    cluster.run(run)
    assert "topic:a" not in sections(run) and run.stats["repeat_suppressed"] == 1


def test_repeat_allowed_once_authors_double(run, now):
    post(run, "topic:a", 9)
    cluster.run(run)
    deliver(run)
    run.now = now + timedelta(hours=10)
    run.start_run()
    post(run, "topic:a", 9, "102")
    post(run, "topic:a", 9, "103")
    cluster.run(run)
    assert sections(run)["topic:a"] == "important"


def test_repeat_allowed_after_the_window(run, now):
    post(run, "topic:a", 9, hours_ago=1)
    cluster.run(run)
    deliver(run)
    run.now = now + timedelta(days=15)
    run.start_run()
    post(run, "topic:a", 9)
    cluster.run(run)
    assert "topic:a" in sections(run)


def test_story_with_no_tracked_author_is_outside_list(run):
    post(run, "topic:bench", 9, "108")
    cluster.run(run)
    assert run.selected[0].outside_list and run.selected[0].n_accounts == 0


def _refs(ctx, pid, quoted):
    ctx.conn.execute(
        "UPDATE posts SET refs = ? WHERE post_id = ?",
        (f'[{{"type": "quoted", "id": "{quoted}"}}]', pid),
    )


def test_reaction_quoting_a_post_joins_its_story(run):
    launch = post(run, "url:northwind.example/blog/atlas-2", 8, "101")
    take = post(run, "topic:atlas-2-hands-on", 6, "102")
    _refs(run, take, launch)
    cluster.run(run)
    (story,) = run.selected
    assert story.story_key == "url:northwind.example/blog/atlas-2"
    assert set(story.post_ids) == {launch, take} and story.n_accounts == 2


def test_reactions_to_the_same_outside_post_are_one_story(run):
    a = post(run, "xpost:777", 7, "101")
    b = post(run, "url:x.com/someone/status/777", 6, "102")  # older key form, same post
    c = post(run, "topic:atlas-pricing-take", 6, "103")
    _refs(run, c, "777")
    cluster.run(run)
    (story,) = run.selected
    assert set(story.post_ids) == {a, b, c}
    assert story.story_key in {"xpost:777", "url:x.com/someone/status/777"}
    keys = {r[0] for r in run.conn.execute("SELECT DISTINCT story_key FROM scores")}
    assert keys == {story.story_key}  # written back, so later runs agree


def test_unrelated_posts_stay_apart(run):
    post(run, "topic:alpha-release", 7, "101")
    post(run, "topic:beta-release", 7, "102")
    cluster.run(run)
    assert len(run.selected) == 2
