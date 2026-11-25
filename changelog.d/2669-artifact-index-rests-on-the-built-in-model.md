### Changed
- **A long re-index of artifacts on the built-in model leaves the CPU free for search.** After a model
  change every artifact is indexed again, and that used to run one job after another with no pause, while
  the same CPU also answers search questions. Each indexing run now waits before the next one, so the
  indexing takes the share of CPU set in `search.embeddings.background_cpu_percent` (25 by default), the
  same as the Collections embedding backfill. An instance with its own embedding endpoint is not affected.
