from datetime import timedelta

import pytest

from xdigest.errors import StepError
from xdigest.llm.fake import FakeLLM
from xdigest.pipeline import fetch, score
from xdigest.pipeline.runner import execute, last_failure
from xdigest.sources.fake import FakePostSource


def test_fake_source_since_id_and_truncation():
    src = FakePostSource()
    first = src.fetch_user_posts("101", since_id=None, start_time=None, limit=2)
    assert [p.post_id for p in first.posts] == ["9012", "9002"]
    assert first.truncated and first.billed_units == 2
    later = src.fetch_user_posts("101", since_id="9002", start_time=None, limit=10)
    assert [p.post_id for p in later.posts] == ["9012"] and not later.truncated


def test_fetch_uses_lookback_advances_since_id_and_writes_ledger(ctx, now):
    fetch.run(ctx)
    ids = {r[0] for r in ctx.conn.execute("SELECT post_id FROM posts")}
    assert "9001" not in ids  # older than first_fetch_lookback_hours
    assert not ids & {"9013", "9014"}  # grok and bench tiers are not on the API lane
    since = ctx.conn.execute("SELECT since_id FROM accounts WHERE handle='ada_ml'").fetchone()[0]
    assert since == "9012"
    rows = ctx.conn.execute(
        "SELECT COUNT(*), SUM(units) FROM spend_ledger WHERE provider='x' AND kind='post_read'"
    ).fetchone()
    assert rows[0] == 6 and rows[1] == len(ids)  # one row per account fetched

    ctx.now = now + timedelta(hours=1)
    fetch.run(ctx)
    assert ctx.stats["posts_read"] == 0  # since_id means nothing is bought twice


def test_malformed_scorer_output_fails_the_step(ctx):
    fetch.run(ctx)
    ctx.services.llm = FakeLLM(malformed=True)
    with pytest.raises(StepError, match="schema") as e:
        score.run(ctx)
    assert e.value.step == "score"


def test_failed_run_records_cause_and_fix(ctx):
    ctx.services.llm = FakeLLM(malformed=True)
    with pytest.raises(StepError):
        execute(ctx)
    row = ctx.conn.execute("SELECT status, last_step FROM runs").fetchone()
    assert tuple(row) == ("failed", "sweep")  # last *finished* step
    failure = last_failure(ctx.conn)
    assert failure.step == "score" and "schema" in failure.cause


def test_unbuilt_real_client_becomes_a_step_error(ctx):
    class NotBuilt:
        def fetch_user_posts(self, *a, **kw):
            raise NotImplementedError("the X API lane is built in milestone M1")

    ctx.services.source = NotBuilt()
    with pytest.raises(StepError, match="M1") as e:
        execute(ctx)
    assert e.value.step == "fetch"


def test_run_delivers_sections_in_order_and_records_ids(ctx, notifier):
    execute(ctx)
    kinds = [m.kind for _, m in notifier.sent]
    assert kinds[0] == "header" and kinds[-1] == "footer"
    assert [m.silent for _, m in notifier.sent] == [False] + [True] * (len(kinds) - 1)
    rows = ctx.conn.execute("SELECT section, message_id FROM digest_items ORDER BY rank").fetchall()
    assert [r[0] for r in rows] == ["important"] * 2 + ["medium"] * 2 + ["low"] * 2
    assert all(r[1] for r in rows if r[0] != "low")
    assert all(r[1] is None for r in rows if r[0] == "low")
    header = ctx.conn.execute("SELECT header_message_id FROM digests").fetchone()[0]
    assert header == notifier.sent[0][0]


def test_zero_stories_posts_nothing_above_the_bar(ctx, notifier, monkeypatch):
    monkeypatch.setattr(ctx.services.llm, "scores", {})
    execute(ctx)
    texts = [m.text for _, m in notifier.sent]
    assert texts[1] == "Nothing above the bar." and texts[-1].startswith("End of digest.")


def test_missing_secret_fails_the_step_that_needs_it(ctx):
    from xdigest import services

    ctx.services = services.real(deliver=False)
    with pytest.raises(StepError) as e:
        execute(ctx)
    assert e.value.step == "fetch"
    assert str(e.value).startswith("Run failed at fetch. Cause: X_BEARER_TOKEN is not set.")


def test_no_deliver_preview_records_no_digest(ctx):
    ctx.services.records_delivery = False
    execute(ctx)
    assert ctx.conn.execute("SELECT COUNT(*) FROM digests").fetchone()[0] == 0
    assert ctx.conn.execute("SELECT COUNT(*) FROM digest_items").fetchone()[0] == 0
    assert ctx.stats["delivered"] == len(ctx.written) > 0


def test_delivered_stories_keep_their_titles(ctx):
    execute(ctx)
    titles = {
        r[0]
        for r in ctx.conn.execute(
            "SELECT s.title FROM digest_items di JOIN stories s USING (story_id)"
        )
    }
    assert None not in titles and {i.title for i in ctx.written} == titles
