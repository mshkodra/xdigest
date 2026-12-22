"""Minimal HTTP GET behind a Transport protocol, so tests swap in recorded responses."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


@dataclass
class Response:
    status: int
    headers: dict[str, str]  # lower-case names
    body: Any  # parsed JSON, or None


class Transport(Protocol):
    def get(self, url: str, *, params: dict, headers: dict) -> Response: ...


class UrllibTransport:
    """Real network access. Raises OSError (URLError) when the host cannot be reached."""

    def __init__(self, timeout: float = 30):
        self.timeout = timeout

    def get(self, url: str, *, params: dict, headers: dict) -> Response:
        full = f"{url}?{urlencode(params)}" if params else url
        try:
            with urlopen(Request(full, headers=headers), timeout=self.timeout) as resp:
                return Response(resp.status, _lower(resp.headers), _json(resp.read()))
        except HTTPError as e:
            return Response(e.code, _lower(e.headers), _json(e.read()))


def _lower(headers) -> dict[str, str]:
    return {k.lower(): v for k, v in dict(headers or {}).items()}


def _json(raw: bytes) -> Any:
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None
