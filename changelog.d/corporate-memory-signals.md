### Added
- **Memory signals from session analysis.** With the new `memory.enabled` setting on (off by default, live, Postgres-only), session analysis records what users teach, correct or find missing in a conversation as memory signals, each with a verbatim quote as evidence. Admins list them with `GET /api/memory/signals` or `agnes admin memory signals list`. This is the first stage of the rebuilt corporate memory; nothing is delivered to agents from it yet.

### Changed
- **Session analysis re-extracts once.** The facet prompt gains a `knowledge_signals` field and its version moves to 2, so instances with session analysis on re-extract their conversation history once, at the usual per-conversation cost. Price it first with `POST /api/admin/session-analysis/backfill/estimate`. Transcripts sent to the model now carry turn markers (`[t3] user: …`).
