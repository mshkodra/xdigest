"""Per-account numbers over a rolling window (section 8): one query, the clock passed in.

A view would have to read SQLite's own clock, which tests and the fixture dry run cannot fix.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from xdigest.db import iso

WINDOW_DAYS = 30  # section 8 defines the numbers over 30 days; part of the rule, not a knob

_QUERY = """
WITH items AS (
  SELECT DISTINCT p.author_id, di.item_id, f.value FROM digest_items di
  JOIN digests d ON d.digest_id = di.digest_id
  JOIN story_posts sp ON sp.story_id = di.story_id
  JOIN posts p ON p.post_id = sp.post_id
  LEFT JOIN feedback f ON f.item_id = di.item_id
  WHERE d.sent_at >= :since
)
SELECT a.user_id, a.handle, a.tier, a.source, a.tier_changed_at, a.bench_reason,
  (SELECT COUNT(*) FROM posts p WHERE p.author_id = a.user_id AND p.lane = 'api'
     AND p.fetched_at >= :since) AS posts_fetched,
  (SELECT COALESCE(SUM(l.cost_usd), 0) FROM spend_ledger l WHERE l.provider = 'x'
     AND l.kind = 'post_read' AND l.ts >= :since
     AND lower(json_extract(l.meta, '$.handle')) = lower(a.handle)) AS cost_usd,
  (SELECT COUNT(*) FROM items i WHERE i.author_id = a.user_id) AS digest_items,
  (SELECT COUNT(*) FROM items i WHERE i.author_id = a.user_id AND i.value = 1) AS thumbs_up,
  (SELECT COUNT(*) FROM items i WHERE i.author_id = a.user_id AND i.value = -1) AS thumbs_down
FROM accounts a
"""


@dataclass
class AccountStats:
    user_id: str
    handle: str
    tier: str
    source: str
    tier_changed_at: str
    bench_reason: str | None
    posts_fetched: int
    cost_usd: float
    digest_items: int
    thumbs_up: int
    thumbs_down: int

    @property
    def cost_per_useful(self) -> float:
        return self.cost_usd / max(self.thumbs_up, 0.5 * self.digest_items, 0.01)

    @property
    def useful(self) -> bool:
        return self.thumbs_up > 0 or self.digest_items > 0


def stats(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    since: datetime | None = None,
    handle: str | None = None,
) -> list[AccountStats]:
    since = since or now - timedelta(days=WINDOW_DAYS)
    sql = _QUERY + (" WHERE a.handle = :handle COLLATE NOCASE" if handle else "")
    sql += (
        " ORDER BY CASE a.tier WHEN 'core' THEN 0 WHEN 'probation' THEN 1 WHEN 'grok' "
        "THEN 2 ELSE 3 END, a.handle COLLATE NOCASE"
    )
    rows = conn.execute(sql, {"since": iso(since), "handle": handle}).fetchall()
    return [AccountStats(**dict(r)) for r in rows]
