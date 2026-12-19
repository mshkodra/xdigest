# migrations

Numbered SQL files (`0001_init.sql`, …) applied in order by the runner in `xdigest/db.py`.

## Belongs here

- Schema changes only, as new numbered files

## Does NOT belong here

- Runner code — see `xdigest/` instead.

## Non-obvious patterns

- Never edit an applied migration; add a new one. Foreign keys on, WAL mode, timestamps as ISO 8601 UTC text.
