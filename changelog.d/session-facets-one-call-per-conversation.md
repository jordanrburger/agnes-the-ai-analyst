### Fixed
- **Session analysis makes one LLM call per conversation again.** The Claude 5
  models think before answering and thinking counts against the response cap,
  so at the old 1200-token cap up to 38% of conversations were cut off and
  retried at two and four times the cap. Each retry billed the whole
  transcript again, at up to 1.6 calls per conversation. The cap is now
  4800 tokens, which covers the longest reply measured. It is a ceiling, not a
  charge. The backfill estimate now prices output at the measured 90th
  percentile instead of at the cap. The memory signal pass had the same
  problem at its 600-token cap and now allows 2400 tokens.
- **A truncated LLM response is recorded as an error in the LLM call ledger.**
  The attempt that stopped at `max_tokens` used to be logged as a successful
  call. It is now `status="error"` with `error_type="LLMTruncatedError"` on
  both the Anthropic/Vertex and the OpenAI-compatible extractors, so retries
  are visible in `/admin/telemetry`.
