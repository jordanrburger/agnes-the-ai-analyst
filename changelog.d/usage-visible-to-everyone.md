### Added
- **Everyone can see everyone's Agnes usage.** Behind the
  `features.usage_visible_to_everyone` switch (off by default), every signed-in person
  who can open the Agnes Usage tables reads all people's rows of `agnes_sessions`,
  `agnes_telemetry`, `agnes_turns` and `agnes_llm_calls` (sessions, tool use, tokens and
  costs per person) through `agnes query`, the MCP `query` tool, `/api/query`, its dry
  run and the table sample, and the "only your own rows" scope note goes away for them.
  The audit log, issue reports, extraction and ingest runs, the LLM calls made for
  another person's own memory and every transcript stay as they are; chat agents,
  channels and service accounts keep their own scope, and the `agnes-usage` package
  grant still decides who sees the tables at all. See `docs/feature-flags.md`.
