"""`xdigest` entry point: one subcommand per stage. Output states the result first."""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from xdigest import accounts, fixtures, handles, messages, services, spend
from xdigest.config import Models, load_dotenv, load_settings
from xdigest.db import connect, db_path, migrate, parse_iso
from xdigest.errors import ConfigError, XDigestError
from xdigest.pipeline import budget, fetch
from xdigest.pipeline.context import RunContext
from xdigest.pipeline.runner import execute, last_failure

# Subcommands whose logic lands in a later milestone (system overview section 11).
LATER = {
    "seed-following": "M4",
    "score": "M2",
    "digest": "M2",
    "inbox": "M3",
    "review": "M4",
    "accounts": "M4",
    "miss": "M4",
    "sweep": "M5",
}


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    load_dotenv()
    try:
        if args.command in LATER:
            return _later(args.command)
        handler = {
            "init-db": _init_db,
            "run": _run,
            "fetch": _fetch,
            "spend": _spend,
            "resolve-handles": _resolve_handles,
            "report-failure": _report_failure,
        }[args.command]
        return handler(args)
    except XDigestError as e:
        print(str(e), file=sys.stderr)
        return 1


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="xdigest", description="AI, SWE and ML digest from X.")
    sub = p.add_subparsers(dest="command", required=True, metavar="<command>")
    sub.add_parser("init-db", help="Create the database")
    run = sub.add_parser("run", help="Whole pipeline, posts a digest")
    mode = run.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Fixtures and fakes, prints to the terminal, needs no keys",
    )
    mode.add_argument(
        "--no-deliver", action="store_true", help="Real data, prints to the terminal, posts nothing"
    )
    for name, text in [
        ("inbox", "Apply Discord reactions and commands"),
        ("fetch", "API lane only"),
        ("sweep", "Search lane only"),
        ("score", "Score unscored posts"),
        ("digest", "Cluster and write only"),
        ("review", "Post the weekly proposals"),
        ("spend", "Spend this month, by provider"),
        ("accounts", "Accounts by tier with 30-day numbers"),
    ]:
        sub.add_parser(name, help=text)
    rf = sub.add_parser("report-failure", help="Post the cause-and-fix message for a failed job")
    rf.add_argument("--step")
    rf.add_argument("--cause")
    rf.add_argument("--fix")
    sub.add_parser("resolve-handles", help="Add handles as core accounts").add_argument("file")
    sub.add_parser("seed-following", help="Export who you follow").add_argument(
        "--out", required=True
    )
    sub.add_parser("miss", help="Why something was missed").add_argument("url")
    return p


def _later(command: str) -> int:
    print(
        f"Not built yet: `xdigest {command}` arrives in milestone {LATER[command]}. "
        "Try `xdigest run --dry-run`.",
        file=sys.stderr,
    )
    return 2


def _init_db(args: argparse.Namespace) -> int:
    path = db_path()
    conn = connect(path)
    applied = migrate(conn)
    conn.close()
    print(f"Database ready at {path}. Applied {applied} new migration(s).")
    return 0


def _run(args: argparse.Namespace) -> int:
    settings = load_settings()
    if args.dry_run:
        return _dry_run(settings)
    conn = connect(db_path())
    migrate(conn)
    ctx = RunContext(
        conn,
        settings,
        services.real(deliver=not args.no_deliver, settings=settings),
        datetime.now(UTC),
    )
    try:
        execute(ctx)
    finally:
        conn.close()
    print(
        f"Run finished: {ctx.stats.get('delivered', 0)} items, "
        f"{ctx.stats['posts_read']} posts read.",
        file=sys.stderr,
    )
    return 0


def _open_db():
    conn = connect(db_path())
    migrate(conn)
    return conn


def _fetch(args: argparse.Namespace) -> int:
    """Budget guard, then the API lane. Real X API; posts nothing."""
    settings = load_settings()
    conn = _open_db()
    ctx = RunContext(
        conn, settings, services.real(deliver=False, settings=settings), datetime.now(UTC)
    )
    try:
        execute(ctx, [("budget", budget.run), ("fetch", fetch.run)], kind="fetch")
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


def _spend(args: argparse.Namespace) -> int:
    settings = load_settings()
    conn = _open_db()
    try:
        print(spend.report(conn, settings, datetime.now(UTC)))
    finally:
        conn.close()
    return 0


def _resolve_handles(args: argparse.Namespace) -> int:
    path = Path(args.file)
    if not path.exists():
        raise ConfigError(args.file, "was not found", "create it with one X handle per line")
    settings = load_settings()
    conn = _open_db()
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


def _dry_run(settings) -> int:
    """In-memory database seeded from fixtures, at the fixtures' clock. No network, no keys."""
    settings = replace(settings, models=Models("fake-scorer", "fake-writer", "fake-sweep"))
    now = parse_iso(fixtures.load("meta.json")["now"])
    conn = connect(":memory:")
    migrate(conn)
    for a in fixtures.load("accounts.json"):
        accounts.insert(
            conn,
            user_id=a["user_id"],
            handle=a["handle"],
            display_name=a.get("display_name"),
            tier=a["tier"],
            source="seed",
            now=now,
        )
    conn.commit()
    ctx = RunContext(conn, settings, services.fakes(), now)
    execute(ctx)
    counts = {s: sum(it.section == s for it in ctx.written) for s in ("important", "medium", "low")}
    sys.stdout.flush()
    print(
        f"\nDry run finished: {counts['important']} important, {counts['medium']} medium, "
        f"{counts['low']} low, from fixtures. No network, no keys.",
        file=sys.stderr,
    )
    return 0


def _report_failure(args: argparse.Namespace) -> int:
    if args.step and args.cause and args.fix:
        step, cause, fix = args.step, args.cause, args.fix
    else:
        failure = None
        if db_path().exists():
            conn = connect(db_path())
            failure = last_failure(conn)
            conn.close()
        step = args.step or (failure.step if failure else "workflow")
        cause = args.cause or (
            failure.cause if failure else "the job failed before the pipeline recorded a cause"
        )
        fix = args.fix or (
            failure.fix if failure else "open the failed job's log in GitHub Actions"
        )
    message = messages.failure(step, cause, fix)
    print(message.text)
    try:
        services.real_notifier().send_text(message.text, silent=False)
    except (NotImplementedError, ConfigError) as e:
        print(f"Not posted to Discord: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
