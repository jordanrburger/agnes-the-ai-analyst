### Changed
- **Collections re-ranking, when `features.collections_rerank` is on, skips lookups.** A query with a digit, fewer than five words or mostly capitalised words (a name or a code) is treated as a lookup and keeps the embeddings-and-words order and sends nothing to the re-ranker, because the re-ranker lost exact matches in the ADR 0015 benchmark. The switch stays off by default.
