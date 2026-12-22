"""CLI commands that work on the real database and real services, one stage at a time."""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
from pathlib import Path

from xdigest import handles, services
from xdigest import spend as spend_report
from xdigest.config import load_settings
from xdigest.db import connect, db_path, migrate
from xdigest.errors import ConfigError
from xdigest.notify.fake import PrintNotifier
from xdigest.pipeline import budget, cluster, deliver, threads, write
from xdigest.pipeline import fetch as fetch_step
from xdigest.pipeline import inbox as inbox_step
from xdigest.pipeline import score as score_step
from xdigest.pipeline.context import RunContext
from xdigest.pipeline.runner import execute


def open_db():
    conn = connect(db_path())
    migrate(conn)
    return conn


def fetch(args: argparse.Namespace) -> int:
    """Budget guard, then the API lane. Real X API; posts nothing."""
    settings = load_settings()
    conn = open_db()
    ctx = RunContext(
        conn, settings, services.real(deliver=False, settings=settings), datetime.now(UTC)
    )
    try:
        execute(ctx, [("budget", budget.run), ("fetch", fetch_step.run)], kind="fetch")
        cost = conn.execute(
            "SELECT COALESCE(SUM(cost_usd), 0) FROM spend_ledger WHERE run_id = ?", (ctx.run_id,)
        ).fetchone()[0]
    finally:
        conn.close()
    st = ctx.stats
    line = (
        f"Fetched {st['posts_read']} posts from {st['accounts_fetched']} accounts "
        f"({st['accounts_truncated']} truncated). Cost: {cost:.3f} USD. "
        f"Budget level {ctx.degrade_level}."
    )
    for key in ("fetch_skipped", "rate_limited_until"):
        if st.get(key):
            line += f" Note: {key.replace('_', ' ')}: {st[key]}."
    print(line)
    return 0


def spend(args: argparse.Namespace) -> int:
    settings = load_settings()
    conn = open_db()
    try:
        print(spend_report.report(conn, settings, datetime.now(UTC)))
    finally:
        conn.close()
    return 0


def resolve_handles(args: argparse.Namespace) -> int:
    path = Path(args.file)
    if not path.exists():
        raise ConfigError(args.file, "was not found", "create it with one X handle per line")
    settings = load_settings()
    conn = open_db()
    try:
        result = handles.resolve_and_add(
            conn,
            settings,
            services.real(deliver=False, settings=settings).source,
            path.read_text(),
            datetime.now(UTC),
        )
    finally:
        conn.close()
    print(result.summary())
    return 0


def score(args: argparse.Namespace) -> int:
    """Score every unscored post with the scorer model."""
    settings = load_settings()
    conn = open_db()
    ctx = RunContext(
        conn, settings, services.real(deliver=False, settings=settings), datetime.now(UTC)
    )
    try:
        execute(ctx, [("score", score_step.run)], kind="score")
        cost = _run_cost(conn, ctx.run_id)
    finally:
        conn.close()
    print(f"Scored {ctx.stats['scored']} posts. Cost: {cost:.4f} USD.")
    return 0


def digest(args: argparse.Namespace) -> int:
    """Cluster, fetch threads and write; print the digest. Posts nothing, records no digest."""
    settings = load_settings()
    conn = open_db()
    ctx = RunContext(
        conn, settings, services.real(deliver=False, settings=settings), datetime.now(UTC)
    )
    steps = [
        ("budget", budget.run),
        ("cluster", cluster.run),
        ("threads", threads.run),
        ("write", write.run),
    ]
    try:
        execute(ctx, steps, kind="digest")
        built = deliver.build(ctx)
        PrintNotifier().send_digest(built)
        cost = _run_cost(conn, ctx.run_id)
    finally:
        conn.close()
    print(f"\nDigest printed: {len(ctx.written)} items. Cost: {cost:.4f} USD. Not posted.")
    return 0


def _run_cost(conn, run_id: int | None) -> float:
    return conn.execute(
        "SELECT COALESCE(SUM(cost_usd), 0) FROM spend_ledger WHERE run_id = ?", (run_id,)
    ).fetchone()[0]


def inbox(args: argparse.Namespace) -> int:
    """Apply Discord reactions and owner commands. Hourly, and at the start of every run."""
    settings = load_settings()
    conn = open_db()
    ctx = RunContext(
        conn, settings, services.real(deliver=True, settings=settings), datetime.now(UTC)
    )
    try:
        execute(ctx, [("inbox", inbox_step.run)], kind="inbox")
    finally:
        conn.close()
    st = ctx.stats
    print(
        f"Inbox done: {st['commands_applied']} commands applied, {st['commands_ignored']} "
        f"ignored, {st['feedback_changed']} feedback changes."
    )
    return 0


def discord_check(args: argparse.Namespace) -> int:
    """Post one message, react to it and read the channel back: proves token, channel id and
    the bot's permissions in one go."""
    notifier = services.real(deliver=True, settings=load_settings()).notifier
    mid = notifier.send_text(
        "Discord check: xdigest can post, react and read here.", reactions=["✅"], silent=True
    )
    notifier.drain_updates(since_message_id=None, watch_message_ids=[mid])
    print(f"Discord check passed: posted message {mid}, added a reaction, read the channel.")
    return 0
