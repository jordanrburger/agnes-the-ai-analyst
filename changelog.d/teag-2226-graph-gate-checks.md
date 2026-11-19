### Added
- **Graph answers about a table or a metric can now say which dependents the graph doesn't record.**
  With `graph.record_unknown_sources` on (off by default), `graph neighbors` and `graph edges` answers that hold a
  table or a metric list data apps, and pipelines that run outside Agnes, as unknown, so an agent doesn't read their
  absence as "nothing depends on it". REST, CLI and MCP all carry it.
- **`scripts/leak_matrix.py --redact` and `scripts/leak_matrix_source_parity.py`** run the graph's source-parity
  check on a live instance with a real non-admin's token, printing only labels, statuses and counts.

### Fixed
- **Graph facets, counts and edges no longer drop to zero after the first new claim on an instance whose graph
  stats were never built.** A single claim, or a scoped stats rebuild after a merge, used to switch every graph read
  to the stats tables while only one collection had stats. Stats now turn on only through the full rebuild
  (`agnes admin graph stats rebuild`), and are kept current from then on.
