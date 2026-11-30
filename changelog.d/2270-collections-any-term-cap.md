### Added
- **An admin can cap how many words the second, any-word pass of a Collections search uses.** On a very large corpus a
  long question could run past the 10 second limit of that pass and come back with fewer results than it should.
  `collections.search_any_term_max_terms` (default 8, so nothing changes until it is lowered) uses the first eight
  different words of the question for that pass; a lower number, at least 1, keeps that many of the longest among its
  first 64 different words. Common filler words are left out in both cases. The first, all-words pass still uses
  every word. It applies to every
  search that uses the Collections index, including the documents gathered for monitored indicators. Editable in
  `/admin/server-config`. Postgres only; the DuckDB backend has no per-word scan to cap. Listed in
  `docs/CONFIGURATION.md`.
