### Fixed
- **A long document search that runs out of time no longer says "search is temporarily unavailable".**
  When the word-by-word part of `collections_search` or `knowledge_search` hits its 10-second limit,
  the search now returns what it found, marked `truncated` with a note to use fewer, more
  distinctive words or a narrower folder. If it found nothing, it answers `search_query_too_broad`
  (`reason: "capped_no_match"`) instead of a 503 that invited a retry of the same query. Long
  natural-language questions on large instances hit this limit on about half of agent searches.
