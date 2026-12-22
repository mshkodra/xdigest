from datetime import timedelta

import pytest

from xdigest.models import FetchResult
from xdigest.pipeline import fetch
from xdigest.sources.x_api import RateLimited


def _fetched(ctx):
    return [
        r[0]
        for r in ctx.conn.execute(
            "SELECT json_extract(meta, '$.handle') FROM spend_ledger WHERE kind = 'post_read' "
            "ORDER BY entry_id"
        )
    ]


def test_off_list_mentions_and_quotes_become_refs(ctx):
    fetch.run(ctx)
    refs = {
        tuple(r) for r in ctx.conn.execute("SELECT target_handle, kind, post_id FROM account_refs")
    }
    assert refs == {("newcomer_nia", "mention", "9003"), ("outside_olga", "quote", "9007")}


def test_rerun_does_not_duplicate_posts_or_refs(ctx, now):
    fetch.run(ctx)
    ctx.conn.execute("UPDATE accounts SET since_id = NULL")
    ctx.now = now + timedelta(minutes=5)
    fetch.run(ctx)
    assert ctx.conn.execute("SELECT COUNT(*) FROM account_refs").fetchone()[0] == 2


def test_level_5_makes_no_x_calls(ctx):
    ctx.degrade_level = 5
    fetch.run(ctx)
    assert ctx.services.source.calls == [] and "level 5" in ctx.stats["fetch_skipped"]


def test_level_4_fetches_once_a_day(ctx, now):
    ctx.degrade_level = 4
    fetch.run(ctx)
    first = len(ctx.services.source.calls)
    ctx.now = now + timedelta(hours=1)
    fetch.run(ctx)
    assert first > 0 and len(ctx.services.source.calls) == first
    assert "already fetched today" in ctx.stats["fetch_skipped"]


def test_level_3_caps_core_and_level_2_probation(ctx):
    ctx.degrade_level = 3
    assert fetch.tier_caps(ctx) == {"core": 5, "probation": 2}
    ctx.degrade_level = 1
    assert fetch.tier_caps(ctx) == {"core": 10, "probation": 5}


def test_cap_below_endpoint_minimum_means_once_a_day(ctx, now):
    ctx.degrade_level = 2  # probation cap 2 < 5
    fetch.run(ctx)
    assert "eval_eli" in _fetched(ctx)
    ctx.now = now + timedelta(hours=2)  # Fri 19:00 PT, same local day
    fetch.run(ctx)
    assert _fetched(ctx).count("eval_eli") == 1


def test_quiet_account_waits_for_next_local_day(ctx, now):
    class Quiet:
        calls = []

        def fetch_user_posts(self, user_id, **kw):
            self.calls.append(user_id)
            return FetchResult([], billed_units=0, truncated=False)

    ctx.services.source = Quiet()
    fetch.run(ctx)
    n = len(Quiet.calls)
    ctx.now = now + timedelta(hours=2)  # same local day (Fri 19:00 PT)
    fetch.run(ctx)
    assert len(Quiet.calls) == n
    ctx.now = now + timedelta(hours=16)  # Sat 09:00 PT
    fetch.run(ctx)
    assert len(Quiet.calls) == 2 * n


def test_rate_limit_stops_the_lane_without_failing(ctx):
    class Limited:
        def fetch_user_posts(self, *a, **kw):
            raise RateLimited("1766300000")

    ctx.services.source = Limited()
    fetch.run(ctx)
    assert ctx.stats["rate_limited_until"] == "1766300000" and ctx.stats["posts_read"] == 0


def test_run_post_cap_stops_the_lane(ctx, settings):
    from dataclasses import replace

    ctx.settings = replace(settings, fetch=replace(settings.fetch, run_post_cap=6))
    fetch.run(ctx)
    assert ctx.stats["fetch_stopped_at_run_cap"] and ctx.stats["posts_read"] <= 6


@pytest.mark.parametrize("tier", ["grok", "bench"])
def test_only_core_and_probation_are_on_the_api_lane(ctx, tier):
    fetch.run(ctx)
    handles = {"grok": "tokens_tom", "bench": "bench_bo"}
    assert handles[tier] not in _fetched(ctx)
