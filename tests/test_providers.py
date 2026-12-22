import json
from dataclasses import replace
from types import SimpleNamespace

import httpx2 as httpx
import openai
import pytest
from openai.types.responses import Response

from xdigest.config_types import LlmOptions
from xdigest.db import REPO_ROOT
from xdigest.llm.providers import LLMError, LLMRefusal, ProviderLLMClient, strict_schema
from xdigest.pipeline import score, write

DIR = REPO_ROOT / "tests" / "fixtures" / "llm_api"


class RecordedClient:
    """Stands in for openai.OpenAI: returns a recorded Response (or raises), keeps the request."""

    def __init__(self, name=None, error=None):
        self.calls = []

        def create(**kw):
            self.calls.append(kw)
            if error:
                raise error
            return Response.model_validate(json.loads((DIR / name).read_text()))

        self.responses = SimpleNamespace(create=create)


def client(options, name=None, error=None):
    rec = RecordedClient(name, error)
    return ProviderLLMClient("unused", options, client=rec), rec


OPTS = LlmOptions(max_tokens=16000, scorer_effort="low", writer_effort=None)


def test_structured_output_request_and_usage():
    llm, rec = client(OPTS, "scorer_ok.json")
    out, usage = llm.complete_json(model="m", system="S", user="U", schema=score.SCHEMA)
    assert out["scores"][0]["story_key"] == "arxiv:2612.04512"
    assert usage.input_tokens == 4200 and usage.output_tokens == 80  # cached tokens included
    req = rec.calls[0]
    assert req["instructions"] == "S" and req["input"] == "U" and req["store"] is False
    fmt = req["text"]["format"]
    assert fmt["type"] == "json_schema" and fmt["strict"] is True and fmt["name"] == "scorer"
    assert req["reasoning"] == {"effort": "low"} and req["max_output_tokens"] == 16000


def test_null_effort_is_omitted():
    llm, rec = client(OPTS, "scorer_ok.json")
    llm.complete_json(model="m", system="S", user="U", schema=write.SCHEMA)
    assert "reasoning" not in rec.calls[0]


def test_refusal_and_truncation_raise():
    llm, _ = client(OPTS, "refusal.json")
    with pytest.raises(LLMRefusal, match="can't help"):
        llm.complete_json(model="m", system="S", user="U", schema=score.SCHEMA)
    llm, _ = client(OPTS, "max_tokens.json")
    with pytest.raises(LLMError, match="max_output_tokens"):
        llm.complete_json(model="m", system="S", user="U", schema=score.SCHEMA)


@pytest.mark.parametrize(
    ("status", "kind", "text"),
    [
        (401, openai.AuthenticationError, "LLM_API_KEY"),
        (404, openai.NotFoundError, "does not know model"),
        (429, openai.RateLimitError, "rate limited"),
        (400, openai.BadRequestError, "rejected the request"),
    ],
)
def test_api_errors_give_cause_and_fix(status, kind, text):
    req = httpx.Request("POST", "https://api.openai.com/v1/responses")
    err = kind("boom", response=httpx.Response(status, request=req), body=None)
    llm, _ = client(OPTS, error=err)
    with pytest.raises(LLMError, match=text):
        llm.complete_json(model="m", system="S", user="U", schema=score.SCHEMA)


def test_strict_schema_closes_objects_and_drops_bounds():
    s = strict_schema(write.SCHEMA)
    item = s["properties"]["items"]["items"]
    assert item["additionalProperties"] is False
    assert set(item["required"]) == set(item["properties"])
    assert "pattern" not in item["properties"]["link"] and "title" not in s
    assert item["properties"]["type"]["type"] == "string"  # strict mode needs a type on enums
    assert "title" in item["properties"] and "title" in item["required"]  # a field, not a label


def test_llm_prices_come_from_config(conn, settings, now):
    from xdigest import ledger
    from xdigest.models import Usage

    prices = {"some-model": {"input_per_mtok": 0.10, "output_per_mtok": 0.50}}
    settings = replace(settings, prices=replace(settings.prices, llm=prices))
    ledger.record_llm(
        conn,
        settings,
        run_id=None,
        now=now,
        model="some-model",
        usage=Usage(input_tokens=1_000_000, output_tokens=1_000_000),
    )
    assert ledger.month_to_date(conn, now)["llm"] == pytest.approx(0.60)


def test_real_services_refuse_models_without_a_price(settings, monkeypatch):
    from xdigest import services
    from xdigest.errors import ConfigError

    monkeypatch.setenv("LLM_API_KEY", "k")
    models = replace(settings.models, scorer="unpriced", writer="unpriced")
    with pytest.raises(ConfigError, match="prices.llm.unpriced"):
        services.require_prices(replace(settings, models=models))
