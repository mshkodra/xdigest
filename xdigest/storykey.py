"""Story keys, in the priority order of section 7.3: arxiv id, GitHub repo, normalized URL,
then the scorer's topic slug. The first three are computed here from links, so the same paper
or repo always lands in the same story whatever the model writes."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit

_ARXIV = re.compile(r"(\d{4}\.\d{4,5})(?:v\d+)?")
_TRACKING = re.compile(r"^(utm_.*|ref|ref_src|s|t|si|fbclid|gclid|mc_[a-z]+)$")
_X_HOSTS = {"x.com", "twitter.com", "mobile.twitter.com"}
_SLUG = re.compile(r"[^a-z0-9]+")
_X_STATUS = re.compile(r"/status(?:es)?/(\d+)")
_OLD_X_KEY = re.compile(r"^url:(?:mobile\.)?(?:x|twitter)\.com/.*?/status/(\d+)")


def x_post_id(key: str) -> str | None:
    """The post a story key points at: `xpost:<id>`, or an older `url:x.com/.../status/<id>`."""
    if key.startswith("xpost:"):
        return key.split(":", 1)[1]
    m = _OLD_X_KEY.match(key)
    return m.group(1) if m else None


def normalize_url(url: str) -> str:
    """Host without www, path without trailing slash, no fragment or tracking parameters."""
    parts = urlsplit(url.strip())
    host = parts.netloc.lower().removeprefix("www.")
    path = parts.path.rstrip("/")
    query = [(k, v) for k, v in parse_qsl(parts.query) if not _TRACKING.match(k.lower())]
    q = f"?{urlencode(query)}" if query else ""
    return f"{host}{path}{q}"


def key_for_url(url: str) -> str | None:
    parts = urlsplit(url.strip())
    host = parts.netloc.lower().removeprefix("www.")
    if not host:
        return None
    segments = [s for s in parts.path.split("/") if s]
    if host in {"arxiv.org", "export.arxiv.org"} and segments:
        m = _ARXIV.search("/".join(segments))
        if m:
            return f"arxiv:{m.group(1)}"
    if host in _X_HOSTS:
        m = _X_STATUS.search(parts.path)
        if m:
            return f"xpost:{m.group(1)}"
    if host == "github.com" and len(segments) >= 2:
        return f"github:{segments[0].lower()}/{segments[1].lower().removesuffix('.git')}"
    return f"url:{normalize_url(url)}"


def story_key(primary_url: str | None, urls: list[str], model_key: str) -> tuple[str, str | None]:
    """(story_key, primary_url). Links outside X win; a link to an X post comes next.

    The scorer's `primary_url` is used only if it is one of the post's own links.
    """
    first = [primary_url] if primary_url and primary_url in urls else []
    candidates = [u for u in [*first, *urls] if u]
    outside = [
        u for u in candidates if urlsplit(u).netloc.lower().removeprefix("www.") not in _X_HOSTS
    ]
    for url in outside + candidates:
        key = key_for_url(url)
        if key:
            return key, url
    return topic_key(model_key), None


def topic_key(model_key: str) -> str:
    """The scorer's `topic:` slug, cleaned to 3-5 lower-case words joined by hyphens."""
    raw = model_key.split(":", 1)[1] if ":" in model_key else model_key
    words = [w for w in _SLUG.split(raw.lower()) if w][:5]
    return "topic:" + ("-".join(words) or "untitled")
