# sources

Data sources behind `PostSource` (X API lane) and `SweepSource` (xAI `x_search` lane), each with a fixture-backed fake.

## Belongs here

- `base.py` protocols, `x_api.py`, `grok.py`, `fake.py` (reads `tests/fixtures/`)

## Does NOT belong here

- Deciding what to fetch, caps, or ledger writes — see `xdigest/pipeline/` instead.

## Non-obvious patterns

- Official X API only: no scraping, no unofficial APIs, never write to X.
- Exclude replies and retweets at fetch time; keep quotes. No `expansions` by default (billing undocumented). Exception: `fetch_post` (for `!missed`) expands the author and is ledgered as one post read plus one user read.
- Sweep items with no cited post URL are dropped here, before they reach `posts`.
- Protocol signatures are a contract: add fields, never remove them.
- HTTP goes through `xdigest/http.py`'s `Transport`. Tests pass `RecordedTransport` (in `fake.py`) with JSON from `tests/fixtures/x_api/`, which use the documented v2 shape and invented accounts. Never commit real post text: the repo is public.
