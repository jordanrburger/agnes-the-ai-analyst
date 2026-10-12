### Added

- Claude Haiku 5.5 (`claude-haiku-5-5`) is offered in the admin model list when the provider cannot list its own models, and is priced in LLM cost accounting at $0.10 / $0.50 per million input / output tokens, or $0.50 / $2.50 when a call's prompt exceeds 100,000 tokens. Graph-ingest run estimates don't price it, because a run's totals can't tell which calls were long. Haiku 4.5 stays in the list.

### Fixed

- A model refusal (`stop_reason: refusal`, which Claude Haiku 5.5 and other current models can return) now surfaces from structured extraction as a refusal instead of a misleading "no text block" format error. Chat auto-titles and the AI-key readiness probes ask for no extended thinking, so their 24- and 1-token caps keep working on models that think by default.
