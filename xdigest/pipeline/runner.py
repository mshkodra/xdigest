"""Run the steps in order, recording progress and any failure on the `runs` row."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable

from xdigest.db import iso, utcnow_iso
from xdigest.errors import StepError, XDigestError
from xdigest.pipeline import (
    budget,
    cluster,
    deliver,
    fetch,
    inbox,
    review,
    score,
    sweep,
    threads,
    write,
)
from xdigest.pipeline.context import RunContext

Step = tuple[str, Callable[[RunContext], None]]

STEPS: list[Step] = [
    ("inbox", inbox.run),
    ("budget", budget.run),
    ("fetch", fetch.run),
    ("sweep", sweep.run),
    ("score", score.run),
    ("cluster", cluster.run),
    ("threads", threads.run),
    ("write", write.run),
    ("deliver", deliver.run),
    ("review", review.run),
]


def execute(ctx: RunContext, steps: list[Step] = STEPS, kind: str = "run") -> None:
    """Run `steps`. On failure, mark the run failed with cause and fix, then raise StepError."""
    cur = ctx.conn.execute(
        "INSERT INTO runs (kind, started_at, status) VALUES (?, ?, 'running')",
        (kind, iso(ctx.now)),
    )
    ctx.run_id = cur.lastrowid
    ctx.conn.commit()
    for name, fn in steps:
        try:
            fn(ctx)
        except Exception as e:  # every failure becomes one cause-and-fix record
            err = _as_step_error(name, e)
            _finish(ctx, "failed", err)
            raise err from e
        ctx.conn.execute("UPDATE runs SET last_step = ? WHERE run_id = ?", (name, ctx.run_id))
        ctx.conn.commit()
    _finish(ctx, "ok")


def last_failure(conn: sqlite3.Connection) -> StepError | None:
    row = conn.execute(
        "SELECT stats, error_cause, error_fix FROM runs WHERE status = 'failed' "
        "ORDER BY run_id DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return None
    stats, cause, fix = row
    step = json.loads(stats or "{}").get("failed_step", "start")
    return StepError(step, cause or "unknown", fix or "see the job log")


def _as_step_error(step: str, e: Exception) -> StepError:
    if isinstance(e, StepError):
        return e
    if isinstance(e, XDigestError):  # config, X API and other errors with a cause and fix
        return StepError(step, e.cause, e.fix)
    if isinstance(e, NotImplementedError):
        return StepError(step, str(e), "use `xdigest run --dry-run` until that milestone is built")
    return StepError(
        step,
        f"{type(e).__name__}: {e}",
        "open the failed job's log in GitHub Actions, fix the cause, then re-run",
    )


def _finish(ctx: RunContext, status: str, err: StepError | None = None) -> None:
    """`last_step` stays the last *finished* step, so a resume knows where to pick up."""
    if err:
        ctx.stats["failed_step"] = err.step
    ctx.conn.execute(
        "UPDATE runs SET status = ?, finished_at = ?, degrade_level = ?, stats = ?, "
        "error_cause = ?, error_fix = ? WHERE run_id = ?",
        (
            status,
            utcnow_iso(),
            ctx.degrade_level,
            json.dumps(ctx.stats),
            err.cause if err else None,
            err.fix if err else None,
            ctx.run_id,
        ),
    )
    ctx.conn.commit()
