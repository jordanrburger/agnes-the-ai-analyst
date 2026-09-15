### Added

- `LLMQuotaExhaustedError` — an exhausted provider budget is now its own error type instead of being reported as `LLMUnsupportedError` / "request rejected by the provider". Anthropic signals a spent workspace budget as a plain `400 invalid_request_error`, indistinguishable by type from a malformed request, so an operator was sent hunting for a request defect that did not exist while the one actionable fact — when access returns — read as incidental detail. The new type keeps the provider's wording (which carries the reset instant) and is not retried, since a spend cap clears on a billing boundary rather than in seconds. An unrecognised quota wording still raises `LLMUnsupportedError`, exactly as before.

### Fixed

- **A builder turn that hits the spend cap stops telling the author to try
  again.** `builder_core.turn_failure` maps every LLM failure to a named kind,
  but the new quota type was not among them, so an exhausted budget arrived as
  the generic `builder_turn_failed` / "Try again." — the one instruction
  guaranteed not to work. It now has `builder_llm_quota_exhausted` and a
  non-retryable hint, with the provider's own words (which carry the reset
  instant) still riding along.
- **A schema field called `billing` is no longer read as an exhausted budget.**
  The matcher tested for the bare word, and providers name schema paths in
  their 400s, so a malformed request mentioning
  `…schema.properties.billing` was typed as a quota failure and sent the
  operator to the invoice rather than to the request. Narrowing it to noun
  phrases was not enough — a property named `billing account` matched too —
  so the matcher now keys on wording only a refusal has (the noun plus its
  verb, or the imperative a provider uses when it wants money), with a
  negative test per pattern and the real refusals covered on the other side.
- The exception is now named in the `extract_json` contract and in the shared
  `StructuredExtractor` protocol, so a caller can discover it without reading
  the Anthropic implementation.
