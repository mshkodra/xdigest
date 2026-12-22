"""Notifier: the only interface that knows how the owner is reached."""

from __future__ import annotations

from typing import Protocol

from xdigest.models import DeliveryReceipt, Digest, Update


class Notifier(Protocol):
    owner_id: str  # only this user's commands are applied

    def send_digest(self, digest: Digest) -> DeliveryReceipt:
        """Header id + one id per Important and Medium item."""
        ...

    def send_text(
        self, text: str, *, reactions: list[str] | None = None, silent: bool = False
    ) -> str:
        """Returns the message id."""
        ...

    def react(self, message_id: str, emoji: str) -> None: ...

    def drain_updates(
        self, *, since_message_id: str | None, watch_message_ids: list[str]
    ) -> list[Update]: ...
