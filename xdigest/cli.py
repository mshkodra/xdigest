"""`xdigest` entry point: one subcommand per stage. Output states the result first."""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from datetime import UTC, datetime

from xdigest import accounts, commands, fixtures, messages, services
from xdigest.config import Models, load_dotenv, load_settings
from xdigest.db import connect, db_path, migrate, parse_iso
from xdigest.errors import XDigestError
from xdigest.pipeline.context import RunContext
from xdigest.pipeline.runner import execute, last_failure

# Subcommands whose logic lands in a later milestone (system overview section 11).
LATER = {
    "sweep": "M5",
}
# Optional in section 8 and needs the owner's X sign-in (OAuth 2.0 user context): not built.
SKIPPED = {
    "seed-following": "it needs a sign-in to your own X account, which xdigest does not do. "
    "Put the handles you want in handles.txt and run `xdigest resolve-handles handles.txt`",
}


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    load_dotenv()
    try:
        if args.command in LATER:
            return _later(args.command)
        if args.command in SKIPPED:
            print(f"Not built: `xdigest {args.command}`: {SKIPPED[args.command]}.", file=sys.stderr)
            return 2
        handler = {
            "init-db": _init_db,
            "run": _run,
            "fetch": commands.fetch,
            "spend": commands.spend,
            "resolve-handles": commands.resolve_handles,
            "score": commands.score,
            "digest": commands.digest,
            "inbox": commands.inbox,
            "discord-check": commands.discord_check,
            "accounts": commands.accounts,
            "review": commands.review,
            "miss": commands.miss,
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
    sub.add_parser("discord-check", help="Post one test message to the Discord channel")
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
    except XDigestError as e:
        print(f"Not posted to Discord: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
