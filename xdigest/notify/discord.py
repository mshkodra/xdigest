"""Discord over REST only: no Gateway, no buttons, no slash commands. Built in milestone M3."""

from __future__ import annotations

from xdigest.models import DeliveryReceipt, Digest, Update

_NOT_BUILT = "Discord delivery is built in milestone M3"


class DiscordRestNotifier:
    def __init__(self, bot_token: str, channel_id: str, owner_id: str):
        self._token = bot_token
        self.channel_id = channel_id
        self.owner_id = owner_id

    def send_digest(self, digest: Digest) -> DeliveryReceipt:
        raise NotImplementedError(_NOT_BUILT)

    def send_text(
        self, text: str, *, reactions: list[str] | None = None, silent: bool = False
    ) -> str:
        raise NotImplementedError(_NOT_BUILT)

    def drain_updates(
        self, *, since_message_id: str | None, watch_message_ids: list[str]
    ) -> list[Update]:
        raise NotImplementedError(_NOT_BUILT)
