"""Shared dataclasses. Interface types follow section 5: add fields, never remove them."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class UserRef:
    user_id: str
    handle: str
    display_name: str | None = None


@dataclass
class Post:
    post_id: str
    author_id: str
    created_at: str
    text: str
    lang: str | None = None
    conversation_id: str | None = None
    is_quote: bool = False
    urls: list[str] = field(default_factory=list)
    mentions: list[str] = field(default_factory=list)
    metrics: dict | None = None
    refs: list[dict] = field(default_factory=list)  # [{"type": "quoted"|"replied_to", "id"}]


@dataclass
class FetchResult:
    posts: list[Post]
    billed_units: int  # resources returned, as the source bills them
    truncated: bool  # more posts existed than `limit`
    authors: dict[str, str] = field(default_factory=dict)  # user id -> handle, when returned


@dataclass
class SweepItem:
    post_url: str  # required; items with no cited post URL are dropped
    author_handle: str
    summary: str  # the post's text as the search model reports it
    created_at: str | None = None


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    tool_calls: int = 0
    x_posts_fetched: int = 0  # xAI x_search bills per post and per profile fetched
    x_users_fetched: int = 0


@dataclass
class SweepResult:
    items: list[SweepItem]
    usage: Usage = field(default_factory=Usage)


@dataclass
class Message:
    """One outgoing bot message. Built and checked only in `messages.py`."""

    text: str
    kind: str  # header, item, item_part, low, footer, notice, reply, failure, budget, proposal
    silent: bool = True
    reactions: list[str] = field(default_factory=list)
    embeds: list[dict] = field(default_factory=list)  # Discord embed objects (digest cards)


@dataclass
class Take:
    """One other person's reaction to a story, shown under the item."""

    handle: str
    text: str
    url: str


@dataclass
class WrittenItem:
    """A story after the writer: what one digest item says."""

    story_id: int
    section: str  # important, medium, low
    title: str
    type: str  # paper, release, repo, post
    body: str
    link: str
    score: float
    why_it_matters: str | None = None
    thread_link: str | None = None
    n_accounts: int = 1
    outside_list: bool = False
    quote_handle: str | None = None  # the lead post, shown quoted under the summary
    quote_text: str | None = None
    quote_url: str | None = None
    takes: list[Take] = field(default_factory=list)


@dataclass
class DigestEntry:
    """One Important or Medium item; long items span more than one message."""

    story_id: int
    section: str
    messages: list[Message]


@dataclass
class Digest:
    header: Message
    items: list[DigestEntry]
    low: list[Message]
    footer: Message


@dataclass
class DeliveryReceipt:
    header_id: str
    item_ids: dict[int, str]  # story_id -> message id of the item's first message


@dataclass
class Reaction:
    message_id: str
    emoji: str
    present: bool


@dataclass
class Command:
    message_id: str
    author_id: str
    text: str
    sent_at: str


Update = Reaction | Command
