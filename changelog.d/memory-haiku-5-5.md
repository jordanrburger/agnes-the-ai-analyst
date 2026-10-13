### Added

- `corporate_memory_v2.model`, editable in `/admin/server-config`, sets the model for the corporate memory signal pass, the improvement agent and memory-check drafting. It's read on every run, so no restart is needed.

### Changed

- Corporate memory runs on Claude Haiku 5.5 (`claude-haiku-5-5`) by default when the AI provider is Anthropic or Vertex. Before, it used `session_analysis.model`, and with no `ai:` block it used Haiku 4.5.
  - Session facet extraction keeps `session_analysis.model`. An instance that pinned Haiku 4.5 there keeps 4.5 for facets, while memory moves to 5.5. To keep memory on 4.5, set `corporate_memory_v2.model` to `claude-haiku-4-5-20251001`.
  - When the provider reports Haiku 5.5 not found or not permitted (for example, a Vertex project that hasn't enabled it in Model Garden), the run uses the previous model and logs a warning.
  - An OpenAI-compatible provider keeps the session analysis model unless `corporate_memory_v2.model` is set.
