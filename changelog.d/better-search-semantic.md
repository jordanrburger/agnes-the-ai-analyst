### Added
- **Artifact search can rank by meaning**, behind the `better_search` switch (off by default): with an embedding
  model configured under `search.embeddings` in `/admin/server-config` (an optional re-ranking model under
  `search.reranker`, an optional API key through `agnes admin search-key set`),
  artifacts and their Pages are indexed by heading section, a search ranks them by meaning, each result names the
  section that matched best (and the Page it is on, as `best_section.page_id` and `page_title`) and the list says `search_mode: semantic` (with `reranked: false` when the re-ranking model failed or ran out
  of time and the results keep the combined meaning and word order). When the embedding model is not reachable or the
  search runs past `search.deadline_ms`, it falls back to word matching and says `search_mode: degraded`. The deadline
  bounds model calls and database statements rather than discarding results: a stage it skips or cuts (re-ranking,
  match snippets, or the meaning ranking when every model slot is busy) leaves `partial: true` on the answer. The Postgres `vector` extension is optional: without it the section vectors are
  stored as arrays and ranked exactly in the app process (up to `search.memory_max_sections`, default 200,000 sections); an instance that gains the extension later switches its
  section index over on the next index sweep.
  Each call to a search model runs in a separate worker process that is killed at the search deadline, so a model
  server that stalls (even before it sends its headers) cannot hold the app's threads or call slots.
  A partial HNSW vector index, built by the index sweep without blocking writes, keeps the meaning ranking fast on
  large instances; the re-ranking model reads each result's title and best section (plus the second-best one when both
  fit in `search.reranker.passage_chars`, default 1,200 characters).
- `agnes artifact list <query>` prints a `search:` line (semantic, re-ranked or word matching) and `--json --envelope` carries `search_mode`, `reranked` and `partial`; search snippets no longer show HTML comment markers from bilingual documents.
