# xdigest

Twice-daily digest of AI, software engineering and ML news from a curated list of X accounts, filtered by an LLM and posted to a private Discord channel in three sections (Important, Medium, Low). Runs as short scheduled GitHub Actions jobs; budget under 50 USD a month.

**Before writing code:** read `docs/STATUS.md` (next action) and `docs/SYSTEM_OVERVIEW.md` (the design; section 2 is settled, section 11 is the build order). `docs/` is gitignored on purpose — never commit it or copy its contents into tracked files.

## Stack

- Python 3.12, one package, CLI entry point `xdigest` (one subcommand per stage)
- SQLite only: `data/xdigest.db` (gitignored; persisted on the `state` branch in CI)
- Official X API (pay per post), xAI `x_search`, an LLM provider, Discord REST
- pytest, ruff; GitHub Actions for scheduling

## Commands

- Install: `pip install -e ".[dev]"`
- Run: `xdigest init-db && xdigest run --dry-run`
- Test: `pytest`
- Lint: `ruff check . && ruff format --check .`

## Directory map

| Path | Purpose |
|---|---|
| `xdigest/` | The package: CLI, config, db, models, `messages.py` |
| `xdigest/sources/` | X API and xAI sweep clients behind `PostSource` / `SweepSource` |
| `xdigest/llm/` | `LLMClient` protocol, providers, fake |
| `xdigest/pipeline/` | One module per run step (inbox … review) |
| `xdigest/notify/` | `Notifier`: Discord REST and fake |
| `migrations/` | Numbered SQL migrations |
| `prompts/` | Scorer, writer and discovery-sweep prompts |
| `tests/` | pytest suite and `tests/fixtures/` |
| `.github/workflows/` | `run.yml`, `inbox.yml`, `ci.yml` |
| `scripts/` | `state.sh`: encrypted `state` branch for the DB |
| `docs/` | Design docs, local only (gitignored) |

Directories with their own CLAUDE.md have scoped rules — read that file before working inside them.

## File size policy

Source files are capped at 300 lines. This is enforced by a PreToolUse hook (`.claude/hooks/check_line_limit.py`) — a Write or Edit that would push a file over the limit is blocked, not just discouraged. Split a growing file into smaller modules instead of raising the limit.

## Non-obvious patterns

- One milestone per session; stop at its acceptance check and rewrite the top of `docs/STATUS.md`.
- Migrations run with foreign keys off and a `foreign_key_check` before commit, so one can rebuild a table (see `0003`). `posts.author_id` is not a foreign key: search-lane posts can be by authors off the list (`author_handle` keeps who wrote them).
- Never: call a real service from a test, scrape or write to X, open a Discord Gateway connection, hard-code model names/prices/caps/thresholds (they live in `config.yaml`).
- Every billable call writes a `spend_ledger` row before the run continues.
- The repo is public, so the `state` branch holds the DB encrypted with `XDIGEST_STATE_KEY` (deviation from section 4.1, which assumed a private repo).
- Live since 2026-12-22: the `state` branch is the source of truth. Before any local real-data command, run `scripts/state.sh pull` (key from `.env`); push back only if the change must persist, and never while a scheduled job may be running.
- All real clients are built (X API, OpenAI, Discord REST, xAI). Each is tested against recorded fixtures or an in-memory fake server, never the network. `xdigest run --dry-run` uses fakes, an in-memory DB and the fixture clock in `tests/fixtures/meta.json`.
- `tests/fixtures/golden_dry_run.txt` is the golden digest. Regenerate it with `xdigest run --dry-run > tests/fixtures/golden_dry_run.txt` only when a change to the output is intended.
- Blocked or unsure: one question under "Needs you" in `docs/STATUS.md` with a default; take the cheaper, conservative option and keep going.

## Adding a new module

Use the `add-module` skill rather than creating a directory by hand — it scaffolds the directory, its scoped CLAUDE.md, and adds a row to the table above.
