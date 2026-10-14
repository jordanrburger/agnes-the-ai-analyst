### Changed
- **Topic clustering in session analysis is on by default.** With
  `session_analysis.enabled` on, `session_analysis.clustering.enabled` now
  defaults to `true`; set it to `false` to keep facets without topics. On an
  image without the `agnes[embeddings]` extra nothing runs, and both the
  Topics section of `/admin/session-analysis` and
  `GET /api/admin/session-analysis/status` (new `clustering: {available,
  reason}` field) say why.
- **Topics are finer and more stable across refits.** `target_topic_size`
  defaults to `20` instead of `200` and now acts as a floor that grows as the
  square root of the corpus, so an instance with ~670 analysed conversations
  gets about 26 topics instead of 3, and one with 25,000 gets about 158. The
  fit uses full KMeans with ten initialisations instead of mini-batch KMeans
  with three, which keeps far more topics intact from one refit to the next.
  `min_topic_size` (5) and `min_conversations` (100) are unchanged. See
  `docs/session-analysis.md` → *How k is chosen*.
