"""Discord over REST only: no Gateway, no buttons, no slash commands (section 7.7 and 7.8).

Posting: one message per call, `@silent` flag on every message but the header and failures,
mentions disabled. Reading: the channel's recent history, paged newest first, gives both new
commands and the reaction counts on watched messages, so inbox needs no Gateway connection.
"""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import quote

from xdigest.errors import XDigestError
from xdigest.http import RequestTransport, Response, UrllibTransport
from xdigest.messages import FEEDBACK, PROPOSAL
from xdigest.models import Command, DeliveryReceipt, Digest, Message, Reaction, Update

BASE = "https://discord.com/api/v10"
SUPPRESS_NOTIFICATIONS = 1 << 12
SUPPRESS_EMBEDS = 1 << 2
PAGE = 100  # Discord's maximum `limit` for channel history
WATCHED_EMOJI = FEEDBACK + PROPOSAL
MAX_TRIES = 4


class DiscordError(XDigestError):
    """A failed Discord call, with the cause and one fix."""


class DiscordRestNotifier:
    def __init__(
        self,
        bot_token: str,
        channel_id: str,
        owner_id: str,
        *,
        transport: RequestTransport | None = None,
        sleep=time.sleep,
        reaction_pause: float = 0.3,
        max_history_pages: int = 10,
    ):
        self._token = bot_token
        self.channel_id = channel_id
        self.owner_id = owner_id
        self._transport = transport or UrllibTransport()
        self._sleep = sleep
        self._reaction_pause = reaction_pause
        self._max_pages = max_history_pages

    # --- sending ------------------------------------------------------------------------------

    def send_digest(self, digest: Digest) -> DeliveryReceipt:
        header_id = self.post(digest.header)
        item_ids: dict[int, str] = {}
        for entry in digest.items:
            for message in entry.messages:
                mid = self.post(message)
                if message.reactions:
                    item_ids[entry.story_id] = mid
            item_ids.setdefault(entry.story_id, mid)
        for message in digest.low:
            self.post(message)
        self.post(digest.footer)
        return DeliveryReceipt(header_id, item_ids)

    def send_text(
        self, text: str, *, reactions: list[str] | None = None, silent: bool = False
    ) -> str:
        return self.post(Message(text, "text", silent=silent, reactions=list(reactions or [])))

    def post(self, message: Message) -> str:
        body: dict[str, Any] = {"content": message.text, "allowed_mentions": {"parse": []}}
        flags = SUPPRESS_NOTIFICATIONS if message.silent else 0
        if message.embeds:
            body["embeds"] = message.embeds
        else:
            flags |= SUPPRESS_EMBEDS  # no link previews under plain messages
        if flags:
            body["flags"] = flags
        sent = self._call("POST", f"/channels/{self.channel_id}/messages", body=body)
        for emoji in message.reactions:
            self.react(sent["id"], emoji)
        return sent["id"]

    def react(self, message_id: str, emoji: str) -> None:
        path = f"/channels/{self.channel_id}/messages/{message_id}/reactions/{quote(emoji)}/@me"
        self._call("PUT", path)
        self._sleep(self._reaction_pause)

    # --- reading ------------------------------------------------------------------------------

    def drain_updates(
        self, *, since_message_id: str | None, watch_message_ids: list[str]
    ) -> list[Update]:
        """Commands newer than `since_message_id` (oldest first), then watched reactions."""
        stop = min([int(i) for i in watch_message_ids if i] + [int(since_message_id or 0)])
        messages = self._history(stop if (watch_message_ids or since_message_id) else None)
        since = int(since_message_id or 0)
        out: list[Update] = []
        for m in sorted(messages, key=lambda m: int(m["id"])):
            author = m.get("author") or {}
            if int(m["id"]) > since and not author.get("bot"):
                out.append(
                    Command(
                        m["id"],
                        str(author.get("id", "")),
                        m.get("content") or "",
                        m.get("timestamp", ""),
                    )
                )
        watched = set(watch_message_ids)
        for m in messages:
            if m["id"] not in watched:
                continue
            counts = {(r.get("emoji") or {}).get("name"): r for r in m.get("reactions") or []}
            for emoji in WATCHED_EMOJI:
                r = counts.get(emoji)
                others = (r["count"] - (1 if r.get("me") else 0)) if r else 0
                out.append(Reaction(m["id"], emoji, others > 0))
        return out

    def _history(self, stop_at: int | None) -> list[dict]:
        """Newest first, paging back until a message at or before `stop_at` (one page if None)."""
        out: list[dict] = []
        before: str | None = None
        for _ in range(self._max_pages):
            params: dict[str, Any] = {"limit": PAGE}
            if before:
                params["before"] = before
            page = self._call("GET", f"/channels/{self.channel_id}/messages", params=params)
            out += page
            if stop_at is None or len(page) < PAGE or int(page[-1]["id"]) <= stop_at:
                break
            before = page[-1]["id"]
        return out

    # --- transport ----------------------------------------------------------------------------

    def _call(self, method: str, path: str, *, params: dict | None = None, body: Any = None):
        headers = {
            "Authorization": f"Bot {self._token}",
            "User-Agent": "DiscordBot (https://github.com/mshkodra/xdigest, 0.1)",
        }
        for attempt in range(1, MAX_TRIES + 1):
            try:
                r = self._transport.request(
                    method, BASE + path, params=params, headers=headers, body=body
                )
            except OSError as e:
                if attempt < 2:
                    self._sleep(2)
                    continue
                raise DiscordError(f"could not reach Discord ({e})", "re-run the job later") from e
            if r.status == 429 and attempt < MAX_TRIES:
                self._sleep(_retry_after(r))
                continue
            if r.status >= 500 and attempt < 2:
                self._sleep(2)
                continue
            if r.status >= 400:
                raise _error(r, method, path)
            if r.headers.get("x-ratelimit-remaining") == "0":
                self._sleep(float(r.headers.get("x-ratelimit-reset-after") or 1))
            return r.body
        raise _error(r, method, path)


def _retry_after(r: Response) -> float:
    if isinstance(r.body, dict) and r.body.get("retry_after") is not None:
        return float(r.body["retry_after"])
    return float(r.headers.get("retry-after") or 1)


def _error(r: Response, method: str, path: str) -> DiscordError:
    detail = r.body.get("message", "") if isinstance(r.body, dict) else ""
    what = f"Discord returned {r.status} for {method} {path.split('/messages')[0]}/messages"
    cause = f"{what}{f' ({detail})' if detail else ''}"
    if r.status == 401:
        return DiscordError(
            cause,
            "reset the bot token in the Discord Developer Portal and "
            "update the DISCORD_BOT_TOKEN secret",
        )
    if r.status == 403:
        return DiscordError(
            cause,
            "give the bot View Channel, Send Messages, Read Message "
            "History and Add Reactions in the channel's permissions",
        )
    if r.status == 404:
        return DiscordError(
            cause,
            "check DISCORD_CHANNEL_ID: right-click the channel, Copy "
            "Channel ID (Developer Mode on)",
        )
    if r.status == 429:
        return DiscordError(cause, "re-run the job in a few minutes")
    return DiscordError(cause, "re-run the job later")
