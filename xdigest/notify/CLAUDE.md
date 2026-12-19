# notify

The `Notifier` protocol and its implementations. The only code that knows how Discord is reached.

## Belongs here

- `base.py`, `discord.py` (REST only), `fake.py`

## Does NOT belong here

- Message text — see `xdigest/messages.py`. What to send and when — see `xdigest/pipeline/` instead.

## Non-obvious patterns

- REST only: no Gateway connection, no buttons, no slash commands, no server.
- Only the digest header notifies; everything else uses the suppress-notifications flag.
- Obey rate-limit headers and pace reaction calls. Split over-length messages; never cut text.
