### Added

- Session analysis can now discover leaf topics by clustering conversation
  facets. An hourly job embeds each conversation's distilled facet text with
  the self-hosted bge-small model and places it against the current topic
  run; a periodic KMeans fit redraws the topics when the run goes stale or
  drifts. Topics carry a provisional name taken from their most
  representative conversation, and appear on `/admin/session-analysis`.
  Off by default (`session_analysis.clustering.enabled`) and requires the
  `agnes[embeddings]` extra — the published `-rich` image — because the
  embedding model and scikit-learn both ship there.

### Internal

- `scikit-learn` is now declared in the `embeddings` extra. It was already
  present in `uv.lock` as a transitive dependency of `sentence-transformers`,
  so this adds a dependency edge rather than a package.
