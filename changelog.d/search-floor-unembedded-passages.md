### Fixed
- **Search with semantic search on no longer hides passages that have no vector yet.** A passage
  ingested before semantic search was on, or still waiting for its re-embedding after a model change,
  could only pass the relevance floor on its word score (`knowledge.retrieval.min_lexical`), so a
  passage matching one of several query words disappeared although the same instance without semantic
  search showed it. Such a passage is now kept when it contains any of the query's content words, as
  on an instance without semantic search; passages with a vector keep the word-or-meaning floor.
