### Added
- Session analysis recognises probe and test conversations (a bare greeting, "are you there", "reply with exactly: OK") without an LLM call. They are counted as "Probe & test" (`probes` in the summary) and left out of every other total, the quality audit, embedding and topic clustering.
- `POST /api/admin/session-analysis/topics/refit?cold=true` asks for a cold topic refit from scratch.
- `session_analysis.clustering.cold_refit_interval_days` (default 30, editable in `/admin/server-config`) sets how often topics are refitted from scratch.

### Changed
- Topic refits now start from the active run's topics and keep their ids, so topics stay stable between refits. A cold refit from scratch runs every `cold_refit_interval_days`, after an embedding change, and on request. Each run records whether it was `warm` or `cold`.
