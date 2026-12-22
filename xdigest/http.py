"""Minimal HTTP client behind a Transport protocol, so tests swap in recorded responses."""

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


class RequestTransport(Protocol):
    def request(
        self, method: str, url: str, *, params: dict | None, headers: dict, body: Any = None
    ) -> Response: ...


class UrllibTransport:
    """Real network access. Raises OSError (URLError) when the host cannot be reached."""

    def __init__(self, timeout: float = 30):
        self.timeout = timeout

    def get(self, url: str, *, params: dict, headers: dict) -> Response:
        return self.request("GET", url, params=params, headers=headers)

    def request(
        self, method: str, url: str, *, params: dict | None, headers: dict, body: Any = None
    ) -> Response:
        full = f"{url}?{urlencode(params)}" if params else url
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers = {**headers, "Content-Type": "application/json"}
        req = Request(full, data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=self.timeout) as resp:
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
