### Fixed
- **`POST /api/kai/tickets` keeps exactly one live egress-ticket set per chat
  even when several mints for the same chat arrive at once.** The previous set
  is retired and the new one minted in one serialized step, so a concurrent
  mint can no longer leave an older turn's `llm`, `mcp`, `otlp` or `git`
  ticket accepted.
