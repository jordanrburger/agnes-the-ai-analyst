### Fixed

- A run that reaches its run budget now fails as `run_budget_exhausted` instead of a generic `engine_error` with an empty `attention_reason`: the chat frame, the synchronous `POST /api/v1/agents/{slug}/responses` answer, the background job and the run all carry the named code, and the run records a one-line `attention_reason`. The broker's `429 run_budget_exhausted` now also carries `x-should-retry: false`.
- The engine's burst limit on a chat turn now reaches the web chat as a named `rate_limited` frame with `retry_after_seconds`, rendered as "wait N seconds and try again", instead of an `engine_error` quoting the raw `429` payload.
