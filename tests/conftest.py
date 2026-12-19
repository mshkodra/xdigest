"""Shared fixtures. The network is blocked for every test: tests never call a real service."""

from __future__ import annotations

import socket
from dataclasses import replace

import pytest

from xdigest import accounts, fixtures, services
from xdigest.config import Models, load_settings
from xdigest.db import REPO_ROOT, connect, migrate, parse_iso
from xdigest.notify.fake import FakeNotifier
from xdigest.pipeline.context import RunContext


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise RuntimeError("Tests must not use the network; use a fake from xdigest/*/fake.py.")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, tmp_path):
    """Run from the repo root with a throwaway DB and no secrets from the developer's shell."""
    monkeypatch.chdir(REPO_ROOT)
    monkeypatch.setenv("XDIGEST_DB", str(tmp_path / "xdigest.db"))
    for name in (
        "X_BEARER_TOKEN",
        "LLM_API_KEY",
        "XAI_API_KEY",
        "DISCORD_BOT_TOKEN",
        "DISCORD_CHANNEL_ID",
        "DISCORD_OWNER_ID",
        "SCORER_MODEL",
        "WRITER_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("xdigest.cli.load_dotenv", lambda: None)


@pytest.fixture
def settings():
    s = load_settings(REPO_ROOT / "config.yaml")
    return replace(s, models=Models("fake-scorer", "fake-writer", "fake-sweep"))


@pytest.fixture
def now():
    return parse_iso(fixtures.load("meta.json")["now"])


@pytest.fixture
def conn(now):
    c = connect(":memory:")
    migrate(c)
    for a in fixtures.load("accounts.json"):
        accounts.insert(
            c,
            user_id=a["user_id"],
            handle=a["handle"],
            display_name=a.get("display_name"),
            tier=a["tier"],
            source="seed",
            now=now,
        )
    c.commit()
    yield c
    c.close()


@pytest.fixture
def notifier():
    return FakeNotifier()


@pytest.fixture
def ctx(conn, settings, now, notifier):
    return RunContext(conn, settings, services.fakes(notifier=notifier), now)
