### Added

- **Admins can read the shadow run results without SQL.** `agnes admin telemetry shadow-runs` (REST
  `GET /api/admin/telemetry/shadow-runs`) shows, per model setup and real-run length, how often the judge found the
  shadow answer as good as the real one, who was better, the cost and wall time of the real run against the shadow
  run, and how often a review asked for a revision. It is there while the `llm_model_routing` switch is on, on
  Postgres-backed instances.
