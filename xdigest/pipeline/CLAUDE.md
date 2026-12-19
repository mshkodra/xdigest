# pipeline

One module per run step: `inbox`, `budget`, `fetch`, `sweep`, `score`, `cluster`, `threads`, `write`, `deliver`, `review`.

## Belongs here

- Step logic, operating on the DB and on injected protocol implementations

## Does NOT belong here

- HTTP clients or provider SDKs — see `xdigest/sources/`, `xdigest/llm/`, `xdigest/notify/` instead.

## Non-obvious patterns

- Every step is idempotent; `runs.last_step` records progress. Re-running must not double-fetch, -score or -post.
- Every billable call writes a `spend_ledger` row before continuing. The budget guard degrades work; it never overspends.
- The account list changes only via an approved proposal or an owner command.
- A missed run is never replayed; the next run covers the gap in one digest.
