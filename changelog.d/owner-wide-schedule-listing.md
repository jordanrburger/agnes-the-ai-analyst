### Added

- `GET /api/v1/agent-schedules` — every schedule you own, across every agent,
  with when each next runs and how its last run actually went. Answering "what
  have I got scheduled" previously meant asking each agent in turn.
- `agnes agent schedule list` now takes the agent slug **optionally**. Omitted,
  it answers across every agent you own — the command-UX standard's "default
  scope is everywhere". MCP gains the matching `agent_schedules`.

### Changed

- A schedule's dispatch status reaches clients as `last_dispatch_status` rather
  than `last_status`. It records whether Agnes managed to *queue* a job
  (`enqueued`/`backlogged`/`failed_enqueue`), never whether the agent
  succeeded, and the old name invited exactly that reading. The per-agent
  route's shape is unchanged.

### Internal

- `agent_schedules` repositories gain `list_for_owner` (both backends, joined to
  `agents` so the agent's name arrives with the row and soft-deleted agents are
  excluded); `agent_runs_pg` gains `latest_for_trigger`.
- The listing degrades rather than failing where `agent_runs` is unavailable:
  schedules exist on both app-state backends, only their outcomes need
  Postgres, and `runs_available` tells a client which case it is looking at so
  "nothing ran" and "we cannot see what ran" do not render identically.
