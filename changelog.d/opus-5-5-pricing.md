### Fixed

- LLM cost accounting prices Claude Opus 5.5 at its own rates ($4 / $20 per million input / output tokens, $0.20 per million cache reads) instead of falling through to Opus 5's $5 / $25, so spend caps, cost dashboards and `llm_calls.priced_as` no longer overstate Opus 5.5 calls. Calls already recorded in `llm_calls` keep the cost they were priced at when written.
