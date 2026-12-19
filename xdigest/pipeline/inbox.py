"""Read Discord reactions and commands and apply them (section 7.8). Built in M3.

M0 only drains updates, so the fake Notifier path runs end to end.
"""

from __future__ import annotations

from xdigest.db import kv_get
from xdigest.pipeline.context import RunContext

DISCORD_CURSOR = "discord_last_message_id"


def run(ctx: RunContext) -> None:
    updates = ctx.services.notifier.drain_updates(
        since_message_id=kv_get(ctx.conn, DISCORD_CURSOR), watch_message_ids=[]
    )
    ctx.stats["updates_seen"] = len(updates)
