### Changed
- **For requests it forwards to the api replicas, Caddy again chooses the
  available replica with the fewest requests in flight.** The random choice
  among api replicas for short requests, shipped in recent stable builds, is
  withdrawn: under a production-like load it raised steady-state latency
  (OTLP p95 from about 40 ms to about 450 ms, heavy queries 2-3.5 times
  slower). The trade-off returns with it: when the other replicas hold
  long-lived MCP streams, a replica that has just restarted draws most short
  requests until the stream counts rebalance, and can refuse telemetry while
  it is overloaded. A deployment with one api upstream address is unaffected.
