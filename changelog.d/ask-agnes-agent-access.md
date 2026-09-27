### Internal
- Added `src.artifacts.agent_access`, the authorisation-owning read path an
  agent will use to fetch an artifact's content and live-query snapshots as
  the caller (Ask Agnes in Artifacts, phase 1). No user-facing surface yet —
  REST/MCP/CLI adapters land in later phase-1 tasks.
