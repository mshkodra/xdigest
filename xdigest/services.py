"""Choose fakes or real clients. Real clients are built only when first used, so a missing
secret fails the step that needs it, with the secret's name and how to set it."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from xdigest.config import require_env
from xdigest.errors import ConfigError
from xdigest.llm.base import LLMClient
from xdigest.llm.fake import FakeLLM
from xdigest.notify.base import Notifier
from xdigest.notify.fake import PrintNotifier
from xdigest.sources.base import PostSource, SweepSource
from xdigest.sources.fake import FakePostSource, FakeSweepSource


@dataclass
class Services:
    source: PostSource
    sweep: SweepSource
    llm: LLMClient
    notifier: Notifier
    records_delivery: bool = True  # False for --no-deliver: print, but record no digest


class _Lazy:
    """Builds the real client on first attribute access."""

    def __init__(self, build):
        self._build = build
        self._client = None

    def __getattr__(self, name: str) -> Any:
        if self._client is None:
            self._client = self._build()
        return getattr(self._client, name)


def fakes(directory: Path | None = None, notifier: Notifier | None = None) -> Services:
    return Services(
        source=FakePostSource(directory),
        sweep=FakeSweepSource(directory),
        llm=FakeLLM(directory),
        notifier=notifier or PrintNotifier(),
    )


def real(*, deliver: bool, settings=None) -> Services:
    """`settings` is needed only for the LLM client's options."""

    def x_api():
        from xdigest.sources.x_api import XApiSource

        return XApiSource(require_env("X_BEARER_TOKEN"))

    def xai():
        from xdigest.sources.grok import XaiSweepSource

        opts = {}
        if settings is not None:
            from xdigest.pipeline.context import read_text

            prompt = read_text("prompts/sweep.md").replace("{{profile}}", read_text("profile.md"))
            opts = {"instructions": prompt, "max_turns": settings.sweep.max_turns}
        return XaiSweepSource(require_env("XAI_API_KEY"), os.environ.get("XAI_MODEL", ""), **opts)

    def llm():
        from xdigest.llm.providers import ProviderLLMClient

        if settings is None:
            raise AssertionError("services.real needs settings to build the LLM client")
        require_prices(settings)
        return ProviderLLMClient(require_env("LLM_API_KEY"), settings.llm)

    def discord():
        from xdigest.notify.discord import DiscordRestNotifier

        opts = {}
        if settings is not None:
            opts = {
                "reaction_pause": settings.discord.reaction_pause_seconds,
                "max_history_pages": settings.discord.history_pages,
            }
        return DiscordRestNotifier(
            require_env("DISCORD_BOT_TOKEN"),
            require_env("DISCORD_CHANNEL_ID"),
            require_env("DISCORD_OWNER_ID"),
            **opts,
        )

    return Services(
        source=_Lazy(x_api),
        sweep=_Lazy(xai),
        llm=_Lazy(llm),
        notifier=_Lazy(discord) if deliver else PrintNotifier(),
        records_delivery=deliver,
    )


def real_notifier() -> Notifier:
    return real(deliver=True).notifier


def require_prices(settings) -> None:
    """Without a price the ledger would record 0 USD and the budget guard would be blind."""
    for role, model in (
        ("SCORER_MODEL", settings.models.scorer),
        ("WRITER_MODEL", settings.models.writer),
    ):
        if model and model not in settings.prices.llm:
            raise ConfigError(
                f"prices.llm.{model}",
                f"is missing ({role})",
                "add its input_per_mtok and output_per_mtok from OpenAI's pricing page to "
                "config.yaml",
            )
