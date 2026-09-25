### Fixed
- **A refused LLM call now records the provider's own classification of the
  refusal, not just the status code.** When an upstream answered with a
  failing status and no exception, the `llm_calls` ledger wrote the status
  code into `error_type` — so the column repeated `http_status` and carried
  nothing. On one instance that left 154 rows all reading `400`, touching 43%
  of chat turns. The `error.type` of the Messages API's error envelope
  (`invalid_request_error`, `overloaded_error`, `rate_limit_error`,
  `authentication_error`, ...) is read from the body the provider already sent
  and used instead, falling back to the status code when the body is not that
  envelope — an HTML page from a proxy, an empty body, a truncated stream
  mirror. The exported span's `error.type` carries the same value, so a trace
  and its ledger row never label one refusal two ways. What it does NOT do:
  tell apart the refusals the provider files under one class — a too-long
  prompt and a rejected parameter are both `invalid_request_error`. Only the
  `message` would say which, and it is deliberately never read: it quotes the
  request back, and this row is written whether or not content export is on.
  For the same reason a `type` that is not the shape of a class name (one
  lowercase snake_case token) is refused rather than stored.
