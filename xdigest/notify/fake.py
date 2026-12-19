"""In-memory Notifier for tests, and a printing one for --dry-run and --no-deliver."""

from __future__ import annotations

import sys
from typing import TextIO

from xdigest.models import Command, DeliveryReceipt, Digest, Message, Reaction, Update


class FakeNotifier:
    """Records every message sent. `updates` is what drain_updates will return."""

    def __init__(self, updates: list[Update] | None = None):
        self.sent: list[tuple[str, Message]] = []
        self.updates = list(updates or [])

    def send_digest(self, digest: Digest) -> DeliveryReceipt:
        header_id = self._post(digest.header)
        item_ids: dict[int, str] = {}
        for entry in digest.items:
            ids = [self._post(m) for m in entry.messages]
            item_ids[entry.story_id] = ids[0]
        for message in digest.low:
            self._post(message)
        self._post(digest.footer)
        return DeliveryReceipt(header_id, item_ids)

    def send_text(
        self, text: str, *, reactions: list[str] | None = None, silent: bool = False
    ) -> str:
        return self._post(Message(text, "text", silent=silent, reactions=list(reactions or [])))

    def drain_updates(
        self, *, since_message_id: str | None, watch_message_ids: list[str]
    ) -> list[Update]:
        watched = set(watch_message_ids)
        out: list[Update] = []
        for u in self.updates:
            if isinstance(u, Command) and (
                since_message_id is None or int(u.message_id) > int(since_message_id)
            ):
                out.append(u)
            elif isinstance(u, Reaction) and u.message_id in watched:
                out.append(u)
        return out

    def _post(self, message: Message) -> str:
        message_id = str(1000 + len(self.sent))
        self.sent.append((message_id, message))
        self.on_post(message)
        return message_id

    def on_post(self, message: Message) -> None:
        pass


class PrintNotifier(FakeNotifier):
    """Prints each message as it would appear in the channel, reactions on their own line."""

    def __init__(self, stream: TextIO | None = None):
        super().__init__()
        self.stream = stream or sys.stdout

    def on_post(self, message: Message) -> None:
        if self.sent[:-1]:
            print(file=self.stream)
        print(message.text, file=self.stream)
        if message.reactions:
            print(" ".join(message.reactions), file=self.stream)
