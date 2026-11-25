### Added
- **Two metrics for watching a better-search rollout.** `agnes_artifact_searches_total` counts artifact searches by
  `mode` (`semantic` or `degraded`) and `partial`, and `agnes_search_model_calls_total` counts search-time calls to the
  embedding and re-ranking models by `result` (`ok`, `error`, `timeout`, `paused`). Both are shipped to Datadog
  (`agnes.artifact.searches.count`, `agnes.search.model_calls.count`) with the next release. See `docs/observability.md`.
