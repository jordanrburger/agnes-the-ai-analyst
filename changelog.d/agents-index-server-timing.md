### Internal
- `GET /api/v1/agents/index` returns a `Server-Timing` header with per-phase durations when the caller is an admin, to locate the remaining latency on a live instance.
