### Fixed
- **A document search that times out in its all-words pass no longer ends in "search is temporarily unavailable".**
  When `collections_search` or `knowledge_search` hits the 35-second limit of its first, all-words query on a
  very large collection, the search now answers `search_query_too_broad` (`reason: "capped_no_match"`) with the
  advice to use fewer, more distinctive words or a narrower folder, and still returns any file-name matches.
  Before, it answered a 503 that invited a retry of the same slow query.
