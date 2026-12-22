import json
from dataclasses import replace
from datetime import date

import pytest

from xdigest import fixtures
from xdigest.db import REPO_ROOT
from xdigest.http import Response
from xdigest.models import SweepItem, SweepResult, Usage
from xdigest.pipeline import sweep
from xdigest.pipeline.runner import execute
from xdigest.sources.grok import XaiError, XaiSweepSource

DIR = REPO_ROOT / "tests" / "fixtures" / "xai"


class Replay:
    def __init__(self, *answers):
        self.answers, self.requests = list(answers), []

    def request(self, method, url, *, params, headers, body=None):
        self.requests.append((method, url, body))
        status, name = self.answers.pop(0)
        payload = json.loads((DIR / name).read_text()) if name else {"error": "bad key"}
        return Response(status, {}, payload)


def _client(*answers):
    t = Replay(*answers)
    return XaiSweepSource(
        "k", "grok-test", instructions="SYS", transport=t, sleep=lambda s: None
    ), t


def test_citation_rule_keeps_only_api_cited_posts():
    client, t = _client((200, "discovery_ok.json"))
    result = client.sweep_topic("find", since=date(2026, 12, 17), until=date(2026, 12, 18))
    assert [i.post_url for i in result.items] == [
        "https://x.com/someone_new/status/9100",
        "https://x.com/ada_ml/status/9101",
    ]
    assert result.usage.x_posts_fetched == 30 and result.usage.tool_calls == 2
    tool = t.requests[0][2]["tools"][0]
    assert tool == {"type": "x_search", "from_date": "2026-12-17", "to_date": "2026-12-19"}
    assert t.requests[0][1] == "https://api.grok.com/v1/responses"


def test_answer_with_no_sources_yields_nothing():
    client, _ = _client((200, "no_sources.json"))
    result = client.sweep_handles(
        ["tokens_tom"], since=date(2026, 12, 17), until=date(2026, 12, 18)
    )
    assert result.items == []


def test_handle_sweep_restricts_handles_and_drops_other_authors():
    client, t = _client((200, "discovery_ok.json"))
    result = client.sweep_handles(
        ["@someone_new"], since=date(2026, 12, 17), until=date(2026, 12, 18)
    )
    assert t.requests[0][2]["tools"][0]["allowed_x_handles"] == ["someone_new"]
    assert [i.author_handle for i in result.items] == ["someone_new"]


def test_bad_key_names_the_fix():
    client, _ = _client((401, None))
    with pytest.raises(XaiError, match="XAI_API_KEY"):
        client.sweep_topic("x", since=date(2026, 12, 17), until=date(2026, 12, 18))


@pytest.fixture
def swept(ctx, settings):
    ctx.settings = replace(settings, models=replace(settings.models, sweep="grok-test"))
    return ctx


def test_sweep_stores_items_and_bills_posts_fetched(swept):
    swept.services.sweep.data["topic"].append(
        {
            "post_url": "https://x.com/ada_ml/status/9101",
            "author_handle": "ada_ml",
            "summary": "tracked author",
        }
    )
    sweep.run(swept)
    rows = swept.conn.execute(
        "SELECT post_id, author_id, author_handle, lane FROM posts "
        "WHERE lane = 'grok' ORDER BY post_id"
    ).fetchall()
    assert [tuple(r) for r in rows] == [
        ("9013", "107", "tokens_tom", "grok"),
        ("9100", "h:someone_new", "someone_new", "grok"),
    ]
    assert swept.stats["sweep_discarded_tracked"] == 1
    kinds = {
        r[0] for r in swept.conn.execute("SELECT kind FROM spend_ledger WHERE provider = 'xai'")
    }
    assert {"tokens_in", "tokens_out", "x_posts_fetched"} <= kinds


def test_discovery_runs_once_per_local_day(swept):
    sweep.run(swept)
    sweep.run(swept)
    assert swept.services.sweep.calls.count("sweep_topic") == 1


def test_skipped_without_model(ctx, settings):
    ctx.settings = replace(settings, models=replace(settings.models, sweep=""))
    sweep.run(ctx)
    assert ctx.stats["sweep_skipped"] == "XAI_MODEL is not set"


def test_skipped_over_budget(swept):
    swept.conn.execute(
        "INSERT INTO spend_ledger (ts, provider, kind, units, unit_cost, cost_usd) "
        "VALUES (?, 'xai', 'x_posts_fetched', 1000, 0.005, 5.0)",
        (fixtures.load("meta.json")["now"],),
    )
    sweep.run(swept)
    assert "reached its 5 USD budget" in swept.stats["sweep_skipped"]


def test_outside_list_item_reaches_the_digest_marked(swept):
    big = SweepItem(
        "https://x.com/someone_new/status/9100",
        "someone_new",
        "Open-weights 3B coder model beats our 7B baseline on HumanEval+ by 4.1 points.",
        "2026-12-18T20:00:00Z",
    )
    swept.services.sweep.sweep_topic = lambda *a, **k: SweepResult([big], Usage())
    scores = swept.services.llm.scores
    scores["9100"] = {
        **scores["9002"],
        "relevance": 7,
        "story_key": "topic:coder-3b",
        "primary_url": None,
    }
    execute(swept)
    item = next(i for i in swept.written if i.outside_list)
    assert item.section == "medium"
