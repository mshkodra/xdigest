"""Anthropic Messages API client returning JSON constrained by a schema (structured outputs).

The pipeline still validates every result against the full schema; this module sends a strict
copy, since structured outputs need `additionalProperties: false`, every property required, and
no numeric or length bounds.
"""

from __future__ import annotations

import json
from typing import Any

import anthropic

from xdigest.config import LlmOptions
from xdigest.errors import XDigestError
from xdigest.models import Usage

FALLBACK_BETA = "server-side-fallback-2026-07-01"
_UNSUPPORTED = {"title", "minimum", "maximum", "minLength", "maxLength", "pattern"}


class LLMError(XDigestError):
    """A failed or unusable LLM call, with the cause and one fix."""


class LLMRefusal(LLMError):
    def __init__(self, category: str | None):
        super().__init__(
            f"the model declined the request ({category or 'no category'})",
            "nothing; the affected posts or items fall back automatically",
        )


class ProviderLLMClient:
    def __init__(self, api_key: str, options: LlmOptions, client: Any = None):
        self._client = client or anthropic.Anthropic(api_key=api_key)
        self._options = options

    def complete_json(
        self, *, model: str, system: str, user: str, schema: dict
    ) -> tuple[dict, Usage]:
        effort = (
            self._options.writer_effort
            if schema.get("title") == "writer"
            else (self._options.scorer_effort)
        )
        request = {
            "model": model,
            "max_tokens": self._options.max_tokens,
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": user}],
            "output_config": {
                "effort": effort,
                "format": {"type": "json_schema", "schema": strict_schema(schema)},
            },
        }
        try:
            if model in self._options.fallbacks_for:
                response = self._client.beta.messages.create(
                    betas=[FALLBACK_BETA], fallbacks="default", **request
                )
            else:
                response = self._client.messages.create(**request)
        except anthropic.AuthenticationError as e:
            raise LLMError(
                "the LLM API rejected LLM_API_KEY (401)",
                "create a new key in the Claude Console and update LLM_API_KEY",
            ) from e
        except anthropic.NotFoundError as e:
            raise LLMError(
                f"the LLM API does not know model {model!r} (404)",
                "set SCORER_MODEL and WRITER_MODEL to current model ids",
            ) from e
        except anthropic.RateLimitError as e:
            raise LLMError(
                "the LLM API is still rate limited after retries (429)", "re-run the job later"
            ) from e
        except anthropic.APIStatusError as e:
            raise LLMError(
                f"the LLM API returned {e.status_code}: {e.message}", "re-run the job later"
            ) from e
        except anthropic.APIConnectionError as e:
            raise LLMError("could not reach the LLM API", "re-run the job later") from e
        return _parse(response)


def _parse(response: Any) -> tuple[dict, Usage]:
    u = response.usage
    usage = Usage(
        input_tokens=(u.input_tokens or 0)
        + (getattr(u, "cache_read_input_tokens", 0) or 0)
        + (getattr(u, "cache_creation_input_tokens", 0) or 0),
        output_tokens=u.output_tokens or 0,
    )
    if response.stop_reason == "refusal":
        details = getattr(response, "stop_details", None)
        raise LLMRefusal(getattr(details, "category", None))
    if response.stop_reason == "max_tokens":
        raise LLMError(
            "the LLM response hit max_tokens before finishing",
            "raise llm.max_tokens in config.yaml or lower score.batch_size",
        )
    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        return json.loads(text), usage
    except ValueError as e:
        raise LLMError("the LLM response was not valid JSON", "re-run the job") from e


def strict_schema(schema: Any) -> Any:
    """A structured-outputs copy: bounds removed, objects closed, every property required."""
    if isinstance(schema, list):
        return [strict_schema(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    out = {k: strict_schema(v) for k, v in schema.items() if k not in _UNSUPPORTED}
    if out.get("type") == "object" and "properties" in out:
        out["additionalProperties"] = False
        out["required"] = list(out["properties"])
    return out
