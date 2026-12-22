"""xAI Responses API with the server-side `x_search` tool (section 7.2). REST, no SDK.

Citation rule, enforced here: an item is kept only if the post it names is among the posts the
API itself cited for this response. With filters set and nothing found the model can answer
from memory with no sources; such text never leaves this module.
"""

from __future__ import annotations

import json
import re
import time
from datetime import date, timedelta
from typing import Any

from xdigest.errors import XDigestError
from xdigest.http import RequestTransport, UrllibTransport
from xdigest.models import SweepItem, SweepResult, Usage

BASE = "https://api.grok.com/v1"  # docs.x.ai redirects to docs.grok.com; examples use this host
MAX_ALLOWED_HANDLES = 20  # x_search rejects more in `allowed_x_handles`
_STATUS = re.compile(r"/status/(\d+)")


class XaiError(XDigestError):
    """A failed xAI call, with the cause and one fix."""


class XaiSweepSource:
    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        instructions: str = "",
        max_turns: int = 2,
        transport: RequestTransport | None = None,
        sleep=time.sleep,
    ):
        self._key = api_key
        self._model = model
        self._instructions = instructions
        self._max_turns = max_turns
        self._transport = transport or UrllibTransport(timeout=180)
        self._sleep = sleep

    def sweep_handles(self, handles: list[str], *, since: date, until: date) -> SweepResult:
        names = [h.lstrip("@") for h in handles][:MAX_ALLOWED_HANDLES]
        ask = (
            "List the significant posts by these accounts in the date range: new results, "
            "releases, numbers, technical findings. Skip chatter, jokes and promotion. "
            f"Accounts: {', '.join('@' + n for n in names)}."
        )
        tool = {"type": "x_search", "allowed_x_handles": names}
        result = self._call(ask, tool, since, until)
        wanted = {n.lower() for n in names}
        result.items = [i for i in result.items if i.author_handle.lower() in wanted]
        return result

    def sweep_topic(self, prompt: str, *, since: date, until: date) -> SweepResult:
        return self._call(prompt, {"type": "x_search"}, since, until)

    def _call(self, ask: str, tool: dict, since: date, until: date) -> SweepResult:
        if not self._model:
            raise XaiError(
                "XAI_MODEL is not set",
                "add XAI_MODEL as a repository secret, or to .env for local runs",
            )
        tool = {
            **tool,
            "from_date": since.isoformat(),
            "to_date": (until + timedelta(days=1)).isoformat(),
        }  # to_date is exclusive
        body = {
            "model": self._model,
            "input": [
                {"role": "system", "content": self._instructions},
                {"role": "user", "content": ask},
            ],
            "tools": [tool],
            "max_turns": self._max_turns,
            "store": False,
        }
        data = self._post("/responses", body)
        return parse_response(data)

    def _post(self, path: str, body: dict) -> dict:
        headers = {"Authorization": f"Bearer {self._key}", "User-Agent": "xdigest"}
        for attempt in (1, 2):
            try:
                r = self._transport.request(
                    "POST", BASE + path, params=None, headers=headers, body=body
                )
            except OSError as e:
                if attempt == 1:
                    self._sleep(2)
                    continue
                raise XaiError(f"could not reach the xAI API ({e})", "re-run the job later") from e
            if r.status == 200:
                return r.body or {}
            if (r.status == 429 or r.status >= 500) and attempt == 1:
                self._sleep(5)
                continue
            raise _error(r.status, r.body, self._model)
        raise AssertionError("unreachable")


def parse_response(data: dict) -> SweepResult:
    u = data.get("usage") or {}
    details = u.get("server_side_tool_usage_details") or {}
    usage = Usage(
        input_tokens=int(u.get("input_tokens") or 0),
        output_tokens=int(u.get("output_tokens") or 0),
        tool_calls=int(details.get("x_search_calls") or u.get("num_server_side_tools_used") or 0),
        x_posts_fetched=int(details.get("x_posts_fetched") or 0),
        x_users_fetched=int(details.get("x_users_fetched") or 0),
    )
    texts, cited = [], set()
    for url in data.get("citations") or []:
        cited.update(_STATUS.findall(str(url)))
    for item in data.get("output") or []:
        if item.get("type") != "message":
            continue
        for part in item.get("content") or []:
            if part.get("type") == "output_text":
                texts.append(part.get("text") or "")
                for a in part.get("annotations") or []:
                    cited.update(_STATUS.findall(str(a.get("url", ""))))
    items = []
    for raw in _json_items("\n".join(texts)):
        if not isinstance(raw, dict):
            continue
        ids = _STATUS.findall(str(raw.get("post_url", "")))
        handle = str(raw.get("author_handle") or "").lstrip("@")
        text = str(raw.get("text") or raw.get("summary") or "").strip()
        if not ids or ids[0] not in cited or not handle or not text:
            continue  # the citation rule: no API-cited post, no item
        items.append(
            SweepItem(
                post_url=f"https://x.com/{handle}/status/{ids[0]}",
                author_handle=handle,
                summary=text,
                created_at=raw.get("created_at") or None,
            )
        )
    return SweepResult(items, usage)


def _json_items(text: str) -> list[Any]:
    """The JSON array in the model's answer, tolerating a code fence or prose around it."""
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end <= start:
        return []
    try:
        value = json.loads(text[start : end + 1])
    except ValueError:
        return []
    return value if isinstance(value, list) else []


def _error(status: int, body: Any, model: str) -> XaiError:
    detail = ""
    if isinstance(body, dict):
        err = body.get("error")
        detail = err.get("message", "") if isinstance(err, dict) else str(err or "")
        detail = detail or str(body.get("message") or "")
    cause = f"the xAI API returned {status}{f' ({detail})' if detail else ''}"
    if status in (401, 403):
        return XaiError(cause, "create a new key at console.x.ai and update XAI_API_KEY")
    if status == 404 or (status == 400 and "model" in str(detail).lower()):
        return XaiError(cause, f"set XAI_MODEL to a current xAI model id (now {model!r})")
    if status == 429:
        return XaiError(cause, "check the xAI account's credits and limits, then re-run")
    return XaiError(cause, "re-run the job later")
