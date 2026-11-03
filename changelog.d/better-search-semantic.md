### Added
- **Artifact search can rank by meaning**, behind the `better_search` switch (off by default): with an embedding
  model configured under `search.embeddings` in `/admin/server-config` (an optional re-ranking model under
  `search.reranker`, an optional API key through `agnes admin search-key set`) and the Postgres `vector` extension,
  artifacts are indexed by heading section, a search ranks them by meaning, each result names the section that matched
  best and the list says `search_mode: semantic`. When the model is not reachable the search falls back to word
  matching and says `search_mode: degraded`.
