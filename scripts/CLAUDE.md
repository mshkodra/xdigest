# scripts

Shell helpers called by the GitHub Actions workflows.

## Belongs here

- `state.sh`: restore and save `data/xdigest.db` on the encrypted `state` branch

## Does NOT belong here

- Pipeline or CLI logic — see `xdigest/` instead. Workflow YAML — see `.github/workflows/`.

## Non-obvious patterns

- The repo is public: the DB is only ever pushed encrypted (`XDIGEST_STATE_KEY`). Never push it in plain text.
- `push` refuses to run unless `pull` succeeded in the same job, so a bad key can never overwrite good state with an empty DB.
