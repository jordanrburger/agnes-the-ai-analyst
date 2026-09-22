### Added

- **`metrics_list` / `metric_get` — the metric registry is finally readable by
  an agent.** `metric_definitions` had no MCP surface at all: of the 134
  foundation tools, not one read a registered metric. REST (`GET /api/metrics`)
  and the CLI (`agnes catalog --metrics [--show <id>]`) always could, so the
  gap only bit the surface that has neither — the chat sandbox on the
  `kai-agent` provider, whose image ships no `agnes` binary. It was told never
  to invent a metric calculation and given no way to read one. The neighbouring
  tools do not substitute: `get_semantic_context` resolves against Ossie
  documents, so a metric imported by `agnes admin metrics import` or authored
  in the UI is invisible to it, and `knowledge_search` returns a metric's name
  and description but never its SQL. Foundation surface only — the stdio
  `agnes mcp` set stays closed, and every caller of it has the CLI.

### Fixed

- **The no-CLI workspace prompt sent the agent to look metrics up where they
  cannot be found.** With `has_cli=False` the "Metrics Workflow" section
  swapped `agnes catalog --metrics` for `glossary_search` /
  `get_semantic_context` — document-shaped lookups that never see a metric
  living only in the registry. It now names `metrics_list` / `metric_get` and
  keeps the other two as the neighbouring lookups they are. The prompt also
  states how many registered metrics the reader can see and in which
  categories; `metrics.count`/`metrics.categories` had been computed and
  documented as template variables but never actually rendered.
