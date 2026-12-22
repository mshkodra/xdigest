from datetime import UTC, datetime

import pytest

from xdigest import ledger
from xdigest.db import kv_get
from xdigest.pipeline import budget

NOW = datetime(2026, 12, 11, 0, 0, tzinfo=UTC)  # 10 days into a 31-day month


def spend_x(conn, usd, when=NOW):
    ledger.record(
        conn,
        run_id=None,
        now=when,
        provider="x",
        kind="post_read",
        units=usd / 0.005,
        unit_cost=0.005,
    )


@pytest.mark.parametrize(
    ("mtd", "level"),
    [
        (0.0, 0),
        (11.0, 0),  # projects to 34.10, under 35
        (11.5, 1),  # 35.65 > 35
        (13.5, 2),  # 41.85 > 40.25
        (15.0, 3),  # 46.50 > 45.50
        (31.6, 4),  # mtd > 31.50
        (35.0, 5),  # mtd >= 35
    ],
)
def test_every_degrade_level(conn, settings, mtd, level):
    if mtd:
        spend_x(conn, mtd)
    assert budget.assess(conn, settings, NOW).level == level


def test_projection_uses_at_least_one_day(conn, settings):
    start = datetime(2026, 12, 1, 1, 0, tzinfo=UTC)
    spend_x(conn, 1.0, start)
    a = budget.assess(conn, settings, start)
    assert a.projected["x"] == pytest.approx(31.0)


def test_last_month_spend_does_not_count(conn, settings):
    spend_x(conn, 40.0, datetime(2026, 11, 30, tzinfo=UTC))
    assert budget.assess(conn, settings, NOW).level == 0


def test_notice_posted_only_when_level_changes(ctx, notifier):
    ctx.now = NOW
    budget.run(ctx)
    assert notifier.sent == [] and kv_get(ctx.conn, "degrade_level") == "0"
    spend_x(ctx.conn, 11.5)
    budget.run(ctx)
    budget.run(ctx)
    texts = [m.text for _, m in notifier.sent]
    assert texts == [
        "Budget: X API projected at 35.65 of 35 USD. Switched to level 1: "
        "skip thread fetch. No action needed."
    ]
    assert not notifier.sent[0][1].silent and ctx.degrade_level == 1


def test_level_2_effect_says_once_a_day_when_cap_is_below_endpoint_minimum(settings):
    assert "probation accounts fetched once a day" in budget.effect(settings, 2)
