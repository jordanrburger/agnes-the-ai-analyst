### Fixed
- **A full-text index rebuild no longer writes a `system.duckdb` WAL that DuckDB
  cannot replay — the failure mode behind silently lost admin state.** When the
  process was killed (or its best-effort checkpoint refused) shortly after a
  glossary/knowledge write rebuilt the BM25 index, the next start hit
  `Cannot drop entry "fts_main_glossary_terms" because there are entries that
  depend on it`, discarded the unreplayable WAL and reopened at the last
  checkpoint — rolling back every system-state write since it, including
  data-source connections registered through the admin UI minutes earlier.
  `PRAGMA create_fts_index(..., overwrite=1)` retires the old index with
  `DROP SCHEMA ... CASCADE`, and DuckDB logs no WAL drop entry for a cascaded
  dependent whose catalog entry was `ALTER`ed in the same process — which the
  FTS builder does to its own tables. Agnes now drops those tables explicitly
  before rebuilding, which DuckDB does log, so the WAL stays replayable and no
  transaction is lost. Reported while working #2352; the recovery path itself
  was working as designed and is unchanged.
