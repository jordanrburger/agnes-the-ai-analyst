### Added
- **Choose which models a semantic source syncs, and what it leaves out of them.**
  On Admin › Semantic sources, **Preview models** in the Add form and the new
  **Edit** action list the models a source sees upstream without importing
  anything. Untick a model to stop syncing it, or leave out single tables,
  columns, metrics, relationships or glossary terms of a model you keep; a
  left-out table also takes the relationships and metrics that use it, and the
  form shows them. What is left out is removed on the next sync and stays out,
  also for a Keboola source synced at sign-in. CLI: `agnes admin semantic
  source preview` and `update`; MCP: `semantic_source_preview` and
  `semantic_source_update`.
- **Each semantic source has its own sync interval.** Every hour, every 6 hours
  (the default), every 12 hours, every day, every week, or only on **Sync
  now**. The scheduled sweep now runs hourly and syncs a source only when it is
  due.

### Fixed
- **A sync no longer counts a detached model as unchanged.** The sync result
  reports detached models separately ("detached 1 (your version kept)"), and
  the models a source left out by its filter.
