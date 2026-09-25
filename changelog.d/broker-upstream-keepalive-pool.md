### Fixed
- **Chat turns no longer lose LLM calls to connect timeouts behind a NAT
  gateway.** The secret broker opened a new TCP + TLS connection — and so a
  new egress-NAT source port — for every LLM call. An instance behind a NAT
  gateway with a small per-VM port allocation ran out of ports during the
  burst of parallel calls that opens a turn, and about a fifth of the calls
  failed with a 15 s `ConnectTimeout`. The broker now reuses one keep-alive
  connection pool per process for Anthropic, Vertex and the dispatcher (up to
  32 idle connections, kept 4 min, longer than the NAT holds a closed connection's port), and re-dials once, after a short jittered
  pause, when a connect fails before any byte was sent. Nothing that failed
  after the connect is replayed. Each failed connect attempt still gets its own
  `llm_calls` row, so a flaky egress stays visible in the ledger.
- **A provider 4xx now says why in the app log.** When the upstream refuses a
  call, the broker logs the provider's error type and message (truncated to
  300 characters) and its request id. The request itself is never logged.
  Until now the ledger held only the status code, so a burst of 400s could
  not be diagnosed.
