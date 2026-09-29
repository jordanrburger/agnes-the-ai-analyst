### Fixed
- **A model steered into emitting deeply nested or oversized-numeric JSON no
  longer crashes the caller with an unhandled error.** Every `json.loads`
  call over model-written text, across all three LLM providers
  (`anthropic`, `openai_compat`, and `vertex`, which inherits the fix), only
  caught `json.JSONDecodeError` — but CPython's C JSON scanner raises a bare
  `RecursionError` on deeply nested input and a bare `ValueError` past
  `sys.get_int_max_str_digits()` on an oversized number, neither of which is
  a `JSONDecodeError`. Both now surface as the existing, already-handled
  `LLMFormatError` — a corporate-memory collection run, an artifact summary,
  or a session-facets extraction batch now fails just the one call instead
  of aborting, and an admin `usage.ask` request gets its documented 502
  instead of an unhandled 500. Not retried by the extractor's own backoff
  loop, matching every other unparseable-response case.
