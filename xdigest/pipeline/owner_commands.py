"""The five owner commands from section 7.8. Each returns its reply; inbox applies them once."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from xdigest import handles, ledger, messages
from xdigest.db import iso
from xdigest.models import Message
from xdigest.pipeline.context import RunContext
from xdigest.schedule import next_run

HELP = [
    "!add @handle: add an account on a trial",
    "!drop @handle: move an account to the bench",
    "!missed <url>: say why a post was not in a digest",
    "!status: accounts, spend and the next digest",
    "!help: this list",
]
_HANDLE = re.compile(r"^@?([A-Za-z0-9_]{1,15})$")


def apply(ctx: RunContext, text: str, sent_at: datetime) -> Message:
    command = " ".join(text.split())
    name, _, arg = command.partition(" ")
    handler = {
        "!add": _add,
        "!drop": _drop,
        "!missed": _missed,
        "!status": _status,
        "!help": _help,
    }.get(name.lower())
    if handler is None:
        return messages.command_reply(
            f"Unknown command {name}. Send !help for the list.", command, sent_at
        )
    result, body = handler(ctx, arg.strip())
    return messages.command_reply(result, command, sent_at, body)


def _add(ctx: RunContext, arg: str):
    m = _HANDLE.match(arg)
    if not m:
        return "Not added: give one X handle, as in !add @karpathy.", []
    handle = m.group(1)
    days = ctx.settings.list.probation_days
    ends = ctx.now + timedelta(days=days)
    when = f"{days}-day trial, ends {ends.astimezone(ctx.settings.tz):%-d %b}"
    row = ctx.conn.execute(
        "SELECT handle, tier FROM accounts WHERE handle = ? COLLATE NOCASE", (handle,)
    ).fetchone()
    if row and row["tier"] != "bench":
        return f"Already on the list: @{row['handle']} ({row['tier']}).", []
    if row:
        ctx.conn.execute(
            "UPDATE accounts SET tier = 'probation', source = 'manual', tier_changed_at = ?, "
            "bench_reason = NULL WHERE handle = ?",
            (iso(ctx.now), row["handle"]),
        )
        return f"Added @{row['handle']} on a {when}.", ["Back from the bench."]
    result = handles.resolve_and_add(
        ctx.conn,
        ctx.settings,
        ctx.services.source,
        handle,
        ctx.now,
        tier="probation",
        origin="manual",
        command="!add",
        run_id=ctx.run_id,
    )
    if not result.added:
        return f"Not added: no X account is called @{handle}.", []
    return f"Added @{result.added[0]} on a {when}.", [f"Lookup cost {result.cost_usd:.3f} USD."]


def _drop(ctx: RunContext, arg: str):
    m = _HANDLE.match(arg)
    if not m:
        return "Not dropped: give one X handle, as in !drop @karpathy.", []
    row = ctx.conn.execute(
        "SELECT handle, tier FROM accounts WHERE handle = ? COLLATE NOCASE", (m.group(1),)
    ).fetchone()
    if row is None:
        return f"Not dropped: @{m.group(1)} is not on the list.", []
    if row["tier"] == "bench":
        return f"Dropped @{row['handle']}.", ["It was already on the bench."]
    ctx.conn.execute(
        "UPDATE accounts SET tier = 'bench', bench_reason = 'manual', tier_changed_at = ? "
        "WHERE handle = ?",
        (iso(ctx.now), row["handle"]),
    )
    return f"Dropped @{row['handle']}.", [f"Was {row['tier']}. Send !add @{row['handle']} to undo."]


def _missed(ctx: RunContext, arg: str):
    from xdigest.pipeline import misses

    return misses.diagnose(ctx, arg)


def _status(ctx: RunContext, arg: str):
    n = ctx.conn.execute("SELECT COUNT(*) FROM accounts WHERE tier != 'bench'").fetchone()[0]
    spend = sum(ledger.month_to_date(ctx.conn, ctx.now).values())
    nxt = next_run(ctx.now, ctx.settings)
    return (
        f"{n} accounts. {spend:.2f} of {ctx.settings.budget_usd.total:g} USD. "
        f"Next digest {nxt:%a %H:%M}."
    ), []


def _help(ctx: RunContext, arg: str):
    return "Five commands:", list(HELP)
