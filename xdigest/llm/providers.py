"""OpenAI Responses API client returning JSON constrained by a schema (structured outputs).

The pipeline still validates every result against the full schema; this module sends a strict
copy, since strict mode needs `additionalProperties: false`, every property required, a type on
every enum, and no numeric or length bounds.
"""

from __future__ import annotations

import json
from typing import Any

import openai

from xdigest.config import LlmOptions
from xdigest.errors import XDigestError
from xdigest.models import Usage

_UNSUPPORTED = {"title", "minimum", "maximum", "minLength", "maxLength", "pattern"}


class LLMError(XDigestError):
    """A failed or unusable LLM call, with the cause and one fix."""


class LLMRefusal(LLMError):
    def __init__(self, detail: str | None):
        super().__init__(
            f"the model declined the request ({detail or 'no reason given'})",
            "nothing; the affected posts or items fall back automatically",
        )


class ProviderLLMClient:
    def __init__(self, api_key: str, options: LlmOptions, client: Any = None):
        self._client = client or openai.OpenAI(api_key=api_key)
        self._options = options

    def complete_json(
        self, *, model: str, system: str, user: str, schema: dict
    ) -> tuple[dict, Usage]:
        task = schema.get("title", "output")
        effort = self._options.writer_effort if task == "writer" else self._options.scorer_effort
        request: dict = {
            "model": model,
            "instructions": system,
            "input": user,
            "max_output_tokens": self._options.max_tokens,
            "store": False,
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": task,
                    "strict": True,
                    "schema": strict_schema(schema),
                }
            },
        }
        if effort:
            request["reasoning"] = {"effort": effort}
        try:
            response = self._client.responses.create(**request)
        except openai.AuthenticationError as e:
            raise LLMError(
                "the OpenAI API rejected LLM_API_KEY (401)",
                "create a new key at platform.openai.com and update LLM_API_KEY",
            ) from e
        except openai.NotFoundError as e:
            raise LLMError(
                f"the OpenAI API does not know model {model!r} (404)",
                "set SCORER_MODEL and WRITER_MODEL to current OpenAI model ids",
            ) from e
        except openai.RateLimitError as e:
            raise LLMError(
                "the OpenAI API is rate limited or out of credit (429)",
                "check billing at platform.openai.com, then re-run",
            ) from e
        except openai.BadRequestError as e:
            raise LLMError(
                f"the OpenAI API rejected the request (400: {e.message})",
                "check llm.scorer_effort and llm.writer_effort suit the model",
            ) from e
        except openai.APIStatusError as e:
            raise LLMError(
                f"the OpenAI API returned {e.status_code}: {e.message}", "re-run the job later"
            ) from e
        except openai.APIConnectionError as e:
            raise LLMError("could not reach the OpenAI API", "re-run the job later") from e
        return _parse(response)


def _parse(response: Any) -> tuple[dict, Usage]:
    u = response.usage
    usage = Usage(input_tokens=u.input_tokens or 0, output_tokens=u.output_tokens or 0)
    for item in response.output or []:
        for part in getattr(item, "content", None) or []:
            if part.type == "refusal":
                raise LLMRefusal(part.refusal)
    if response.status == "incomplete":
        reason = getattr(response.incomplete_details, "reason", None)
        if reason == "content_filter":
            raise LLMRefusal("content filter")
        raise LLMError(
            f"the LLM response stopped early ({reason})",
            "raise llm.max_tokens in config.yaml or lower score.batch_size",
        )
    try:
        return json.loads(response.output_text), usage
    except ValueError as e:
        raise LLMError("the LLM response was not valid JSON", "re-run the job") from e


def strict_schema(schema: Any) -> Any:
    """A strict-mode copy: bounds removed, objects closed, every property required."""
    if isinstance(schema, list):
        return [strict_schema(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    out = {k: strict_schema(v) for k, v in schema.items() if k not in _UNSUPPORTED}
    if isinstance(schema.get("properties"), dict):  # field names, not keywords: keep every one
        out["properties"] = {k: strict_schema(v) for k, v in schema["properties"].items()}
    if "enum" in out and "type" not in out:
        out["type"] = "string"
    if out.get("type") == "object" and "properties" in out:
        out["additionalProperties"] = False
        out["required"] = list(out["properties"])
    return out
