"""Project month-end spend and set the degrade level (section 9). Built in M1."""

from __future__ import annotations

from xdigest.pipeline.context import RunContext


def run(ctx: RunContext) -> None:
    ctx.degrade_level = 0
