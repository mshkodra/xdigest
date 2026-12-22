"""Which of the writer's reactions to show. Each is checked on its own and dropped, never
retried: a bad reaction should not cost the item or another writer call.

A reaction is kept when it names a post in the story other than the lead (which the card
already quotes), is not by an author already quoted, and every number in it appears in that
post. At most the story's `max_reactions`.
"""

from __future__ import annotations

from xdigest.models import Take
from xdigest.pipeline.write_checks import numbers


def kept_reactions(item: dict, story: dict) -> list[Take]:
    posts = {p["post_id"]: p for p in story["posts"]}
    lead = story["posts"][0]
    seen = {lead["author"].lower()}
    out: list[Take] = []
    for r in item.get("reactions") or []:
        if len(out) >= story.get("max_reactions", 0):
            break
        post = posts.get(str(r.get("post_id")))
        text = (r.get("summary") or "").strip()
        if post is None or post is lead or not text or post["author"].lower() in seen:
            continue
        if numbers(text) - numbers(post["text"] + " " + " ".join(post["urls"])):
            continue
        seen.add(post["author"].lower())
        out.append(Take(post["author"], text, post["url"]))
    return out
