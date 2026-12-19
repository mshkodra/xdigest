"""Weekly list review on the first run on or after `schedule.review_day` (section 8).
Built in M4; a no-op until then."""

from __future__ import annotations

from xdigest.pipeline.context import RunContext


def run(ctx: RunContext) -> None:
    return None
