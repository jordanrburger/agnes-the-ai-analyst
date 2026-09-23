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
- The topics table on `/admin/session-analysis` now shows each topic's
  conversation counts by source, so a corpus that comes to dominate a
  shared topic run is visible at a glance.

### Fixed

- Each topic's size and share on `/admin/session-analysis` now reflect its
  current membership rather than the count captured at the last fit —
  conversations placed by the hourly incremental job between fits no longer
  leave the page showing stale numbers.
- The clustering availability check now reports a missing `scikit-learn`
  install separately from a missing embedding model, and a recovered
  assign-job attempt no longer keeps reporting the embedder as degraded
  until the next scheduled run.
- Switching the configured embedding model (`AGNES_EMBED_MODEL`) now
  correctly triggers a re-embed of the whole corpus, instead of silently
  mixing vectors from the old and new models in the same topic run.

### Internal

- `scikit-learn` is now declared in the `embeddings` extra. It was already
  present in `uv.lock` as a transitive dependency of `sentence-transformers`,
  so this adds a dependency edge rather than a package.
