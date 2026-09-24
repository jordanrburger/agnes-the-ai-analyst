### Fixed
- **A refused LLM call now records why the provider refused, not just that it
  did.** When an upstream answered with a failing status and no exception, the
  `llm_calls` ledger wrote the status code into `error_type` — so the column
  repeated `http_status` and carried nothing. On one instance that left 154
  rows all reading `400`, touching 43% of chat turns, with no way to tell a
  too-long prompt from a bad model name from a rejected parameter. The
  provider's own classification (`error.type` in the Messages API's error
  envelope, e.g. `invalid_request_error`, `overloaded_error`) is read from the
  body it already sent and used instead, falling back to the status code when
  the body is not that envelope — an HTML page from a proxy, an empty body, a
  truncated stream mirror. Only `type` is read, never `message`: the message
  quotes the request back and this row is written whether or not content
  export is on.
