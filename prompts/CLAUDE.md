# prompts

LLM prompt files: `scorer.md`, `writer.md`, `sweep_discovery.md`.

## Belongs here

- Prompt text and the relevance anchors / writing rules they state

## Does NOT belong here

- Code that assembles prompts or validates output — see `xdigest/pipeline/` instead.

## Non-obvious patterns

- Sentence ceilings and thresholds are injected from config, not written as literals.
- The writer works only from supplied posts: no number or name absent from the input.
