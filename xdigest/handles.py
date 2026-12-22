"""`xdigest resolve-handles`: add the owner's handles as `core` accounts (section 8, Seeding).

An owner command, so it may change the account list. One user read is billed per user returned.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime

from xdigest import accounts, ledger
from xdigest.config import Settings
from xdigest.sources.base import PostSource

_HANDLE = re.compile(r"^[A-Za-z0-9_]{1,15}$")


@dataclass
class ResolveResult:
    added: list[str] = field(default_factory=list)
    already: list[str] = field(default_factory=list)
    not_found: list[str] = field(default_factory=list)
    invalid: list[str] = field(default_factory=list)
    cost_usd: float = 0.0

    def summary(self) -> str:
        lines = [f"Added {len(self.added)} core account(s)" + _list(self.added) + "."]
        if self.already:
            lines.append(f"Already on the list: {_join(self.already)}.")
        if self.not_found:
            lines.append(f"Not found on X: {_join(self.not_found)}. Fix: check the spelling.")
        if self.invalid:
            lines.append(f"Skipped, not a valid handle: {', '.join(self.invalid)}.")
        lines.append(f"Cost: {self.cost_usd:.3f} USD.")
        return "\n".join(lines)


def parse(text: str) -> tuple[list[str], list[str]]:
    """Handles from a file: one per line, optional @, # comments. Returns (valid, invalid)."""
    valid, invalid, seen = [], [], set()
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        handle = line.lstrip("@").removeprefix("https://x.com/").strip("/")
        if not _HANDLE.match(handle):
            invalid.append(line)
        elif handle.lower() not in seen:
            seen.add(handle.lower())
            valid.append(handle)
    return valid, invalid


def resolve_and_add(
    conn: sqlite3.Connection,
    settings: Settings,
    source: PostSource,
    text: str,
    now: datetime,
    *,
    tier: str = "core",
    origin: str = "seed",
    command: str = "resolve-handles",
    run_id: int | None = None,
) -> ResolveResult:
    handles, invalid = parse(text)
    result = ResolveResult(invalid=invalid)
    existing = {r[0].lower(): r[0] for r in conn.execute("SELECT handle FROM accounts")}
    todo = [h for h in handles if h.lower() not in existing]
    result.already = [existing[h.lower()] for h in handles if h.lower() in existing]
    if not todo:
        return result
    users = source.resolve_users(todo)
    price = settings.prices.x_user_read
    ledger.record(
        conn,
        run_id=run_id,
        now=now,
        provider="x",
        kind="user_read",
        units=len(users),
        unit_cost=price,
        meta={"command": command},
    )
    result.cost_usd = len(users) * price
    for u in users:
        accounts.insert(
            conn,
            user_id=u.user_id,
            handle=u.handle,
            display_name=u.display_name,
            tier=tier,
            source=origin,
            now=now,
        )
        result.added.append(u.handle)
    conn.commit()
    found = {u.handle.lower() for u in users}
    result.not_found = [h for h in todo if h.lower() not in found]
    return result


def _list(handles: list[str]) -> str:
    return f": {_join(handles)}" if handles else ""


def _join(handles: list[str]) -> str:
    return ", ".join(f"@{h}" for h in handles)
