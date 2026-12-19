# xdigest (package)

Top-level package: `cli.py`, `config.py`, `db.py`, `models.py`, `messages.py`.

## Belongs here

- CLI wiring (one subcommand per stage), typed settings from `config.yaml` + env vars
- DB connection and migration runner; shared dataclasses
- `messages.py`: builds every outgoing bot message and `check()`s it (section 3 of the overview)

## Does NOT belong here

- Pipeline logic or calls to external services — see `xdigest/pipeline/`, `xdigest/sources/`, `xdigest/llm/`, `xdigest/notify/` instead.

## Non-obvious patterns

- Config validation errors must name the bad key. CLI output states the result first; failures give the cause and one fix.
- Secrets come only from env vars; never read them from `config.yaml`.
