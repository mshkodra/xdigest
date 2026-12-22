"""In-memory Notifier for tests, and a printing one for --dry-run and --no-deliver."""

from __future__ import annotations

import sys
from typing import TextIO

from xdigest.models import Command, DeliveryReceipt, Digest, Message, Reaction, Update


class FakeNotifier:
    """Records every message sent. `updates` is what drain_updates will return."""

    owner_id = "42"

    def __init__(self, updates: list[Update] | None = None):
        self.sent: list[tuple[str, Message]] = []
        self.updates = list(updates or [])
        self.reacted: list[tuple[str, str]] = []

    def react(self, message_id: str, emoji: str) -> None:
        self.reacted.append((message_id, emoji))

    def send_digest(self, digest: Digest) -> DeliveryReceipt:
        header_id = self._post(digest.header)
        item_ids: dict[int, str] = {}
        for entry in digest.items:
            ids = [self._post(m) for m in entry.messages]
            with_reactions = [i for i, m in zip(ids, entry.messages, strict=True) if m.reactions]
            item_ids[entry.story_id] = (with_reactions or ids)[-1]  # where feedback is read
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


def render_card(card: dict) -> str:
    """A Discord embed as terminal text: a bar down the left, title with its link on top."""
    lines = [f"**{card['title']}**" + (f" <{card['url']}>" if card.get("url") else "")]
    lines += card.get("description", "").splitlines()
    if card.get("footer"):
        lines.append(card["footer"]["text"])
    return "\n".join(f"┃ {line}".rstrip() for line in lines)


class PrintNotifier(FakeNotifier):
    """Prints each message as it would appear in the channel, reactions on their own line."""

    def __init__(self, stream: TextIO | None = None):
        super().__init__()
        self.stream = stream or sys.stdout

    def on_post(self, message: Message) -> None:
        if self.sent[:-1]:
            print(file=self.stream)
        if message.text:
            print(message.text, file=self.stream)
        for card in message.embeds:
            print(render_card(card), file=self.stream)
        if message.reactions:
            print(" ".join(message.reactions), file=self.stream)


class FakeDiscordServer:
    """An in-memory Discord channel behind the `request` transport shape, for testing the real
    REST client. `fail_next` holds (status, body, headers) answers served before normal ones."""

    BOT_ID = "900"

    def __init__(self, channel_id: str = "C1", owner_id: str = "42"):
        self.channel_id, self.owner_id = channel_id, owner_id
        self.messages: dict[str, dict] = {}
        self.requests: list[tuple[str, str, dict | None, object]] = []
        self.fail_next: list[tuple[int, object, dict]] = []
        self._next_id = 5000

    def request(self, method, url, *, params, headers, body=None):
        from urllib.parse import unquote

        from xdigest.http import Response

        self.requests.append((method, url, params, body))
        if self.fail_next:
            status, payload, extra = self.fail_next.pop(0)
            return Response(status, dict(extra), payload)
        path = url.split("/api/v10")[1]
        base = f"/channels/{self.channel_id}/messages"
        if not path.startswith(base):
            return Response(404, {}, {"message": "Unknown Channel", "code": 10003})
        rest = path[len(base) :]
        if method == "POST" and rest == "":
            msg = self._add(self.BOT_ID, body["content"], bot=True, flags=body.get("flags", 0))
            msg["embeds"] = body.get("embeds", [])
            return Response(200, {}, msg)
        if method == "PUT" and rest.endswith("/@me"):
            mid, emoji = rest.split("/")[1], unquote(rest.split("/")[3])
            self._react(mid, emoji, me=True)
            return Response(204, {}, None)
        if method == "GET" and rest == "":
            ids = sorted(self.messages, key=int, reverse=True)
            if (params or {}).get("before"):
                ids = [i for i in ids if int(i) < int(params["before"])]
            return Response(200, {}, [self.messages[i] for i in ids[: params["limit"]]])
        return Response(404, {}, {"message": "Unknown route"})

    def owner_says(self, text: str, author_id: str | None = None) -> str:
        return self._add(author_id or self.owner_id, text)["id"]

    def owner_reacts(self, message_id: str, emoji: str, present: bool = True) -> None:
        self._react(message_id, emoji, me=False, remove=not present)

    def _add(self, author_id: str, content: str, *, bot: bool = False, flags: int = 0) -> dict:
        self._next_id += 1
        mid = str(self._next_id)
        self.messages[mid] = {
            "id": mid,
            "content": content,
            "flags": flags,
            "reactions": [],
            "timestamp": f"2026-12-22T01:{self._next_id % 60:02d}:00+00:00",
            "author": {"id": author_id, "bot": bot},
        }
        return self.messages[mid]

    def _react(self, mid: str, emoji: str, *, me: bool, remove: bool = False) -> None:
        reactions = self.messages[mid]["reactions"]
        r = next((x for x in reactions if x["emoji"]["name"] == emoji), None)
        if r is None:
            if remove:
                return
            r = {"emoji": {"name": emoji}, "count": 0, "me": False}
            reactions.append(r)
        r["count"] += -1 if remove else 1
        if me:
            r["me"] = True
        if r["count"] <= 0:
            reactions.remove(r)
