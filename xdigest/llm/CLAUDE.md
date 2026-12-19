# llm

The `LLMClient` protocol (`complete_json`), real providers, and a fake.

## Belongs here

- `base.py`, `providers.py`, `fake.py`; returning `Usage` so callers can write ledger rows

## Does NOT belong here

- Prompts — see `prompts/`. Scoring/writing logic — see `xdigest/pipeline/` instead.

## Non-obvious patterns

- Model names and prices come from config, never literals.
- Outputs are schema-validated at runtime; the fake must be able to return malformed output to test the failure path.
