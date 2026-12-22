import json
from types import SimpleNamespace

import anthropic
import pytest

from xdigest.db import REPO_ROOT
from xdigest.llm.providers import LLMError, LLMRefusal, ProviderLLMClient, strict_schema
from xdigest.pipeline import score

DIR = REPO_ROOT / "tests" / "fixtures" / "llm_api"


class RecordedClient:
    """Stands in for anthropic.Anthropic: returns a recorded Message, keeps the request."""

    def __init__(self, name):
        message = anthropic.types.Message.model_validate(json.loads((DIR / name).read_text()))
        self.calls = []
        create = lambda **kw: (self.calls.append(kw), message)[1]  # noqa: E731
        self.messages = SimpleNamespace(create=create)
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=create))


def client(settings, name):
    rec = RecordedClient(name)
    return ProviderLLMClient("unused", settings.llm, client=rec), rec


def test_structured_output_request_and_usage(settings):
    llm, rec = client(settings, "scorer_ok.json")
    out, usage = llm.complete_json(
        model="claude-haiku-5-5", system="S", user="U", schema=score.SCHEMA
    )
    assert out["scores"][0]["story_key"] == "arxiv:2612.04512"
    assert usage.input_tokens == 4200 and usage.output_tokens == 80  # cache reads counted
    req = rec.calls[0]
    assert req["output_config"]["effort"] == "low"
    assert req["output_config"]["format"]["type"] == "json_schema"
    assert req["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "fallbacks" not in req  # haiku is not in llm.fallbacks_for


def test_fallback_models_use_the_beta(settings):
    llm, rec = client(settings, "scorer_ok.json")
    llm.complete_json(model="claude-sonnet-5-5", system="S", user="U", schema=score.SCHEMA)
    assert rec.calls[0]["fallbacks"] == "default"
    assert rec.calls[0]["betas"] == ["server-side-fallback-2026-07-01"]


def test_refusal_and_max_tokens_raise(settings):
    llm, _ = client(settings, "refusal.json")
    with pytest.raises(LLMRefusal, match="cyber"):
        llm.complete_json(model="m", system="S", user="U", schema=score.SCHEMA)
    llm, _ = client(settings, "max_tokens.json")
    with pytest.raises(LLMError, match="max_tokens"):
        llm.complete_json(model="m", system="S", user="U", schema=score.SCHEMA)


def test_strict_schema_closes_objects_and_drops_bounds():
    s = strict_schema(score.SCHEMA)
    item = s["properties"]["scores"]["items"]
    assert item["additionalProperties"] is False
    assert set(item["required"]) == set(item["properties"])
    assert "minimum" not in item["properties"]["relevance"] and "title" not in s


def test_llm_prices_come_from_config(conn, settings, now):
    from xdigest import ledger
    from xdigest.models import Usage

    ledger.record_llm(
        conn,
        settings,
        run_id=None,
        now=now,
        model="claude-haiku-5-5",
        usage=Usage(input_tokens=1_000_000, output_tokens=1_000_000),
    )
    assert ledger.month_to_date(conn, now)["llm"] == pytest.approx(0.60)
