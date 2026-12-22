"""State shared by the steps of one run."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from xdigest import ledger
from xdigest.config import Settings
from xdigest.db import REPO_ROOT
from xdigest.models import Usage, WrittenItem
from xdigest.services import Services


@dataclass
class SelectedStory:
    story_id: int
    story_key: str
    section: str
    score: float
    primary_url: str | None
    post_ids: list[str]
    n_accounts: int
    outside_list: bool
    breaking: bool = False
    thread_link: str | None = None


@dataclass
class RunContext:
    conn: sqlite3.Connection
    settings: Settings
    services: Services
    now: datetime  # UTC
    run_id: int | None = None
    degrade_level: int = 0
    stats: dict = field(default_factory=lambda: {"posts_read": 0})
    selected: list[SelectedStory] = field(default_factory=list)
    written: list[WrittenItem] = field(default_factory=list)

    def spend(
        self, provider: str, kind: str, units: float, unit_cost: float, meta: dict | None = None
    ) -> None:
        ledger.record(
            self.conn,
            run_id=self.run_id,
            now=self.now,
            provider=provider,
            kind=kind,
            units=units,
            unit_cost=unit_cost,
            meta=meta,
        )

    def spend_llm(self, model: str, usage: Usage) -> None:
        ledger.record_llm(
            self.conn, self.settings, run_id=self.run_id, now=self.now, model=model, usage=usage
        )


def read_text(relative: str) -> str:
    """A repo text file (prompt or profile); the working directory's copy wins. Missing → ''."""
    for base in (Path.cwd(), REPO_ROOT):
        path = base / relative
        if path.exists():
            return path.read_text()
    return ""


def post_url(handle: str, post_id: str) -> str:
    return f"https://x.com/{handle}/status/{post_id}"
