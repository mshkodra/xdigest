# tests

pytest suite. Recorded JSON fixtures live in `tests/fixtures/`.

## Belongs here

- Unit tests, one golden end-to-end test on fakes, fixtures for fakes and real-client tests

## Does NOT belong here

- Fake implementations themselves — see `xdigest/*/fake.py` instead.

## Non-obvious patterns

- No network, ever. Real clients are tested against recorded fixtures.
- Run `messages.check` on every message built in every test.
