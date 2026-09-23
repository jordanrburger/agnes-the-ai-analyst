### Added

- Agent runs: report what became of a run's work — its pull request merged,
  closed, reverted, reopened, or a custom outcome — with
  `POST /api/v1/agents/{slug}/runs/{run_id}/outcome` (`{result, kind, url?,
  note?}`), the MCP tool `agent_run_report_outcome`, or
  `agnes agent run outcome <slug> <run_id> --result success|failure --kind
  <kind>`. Owner only (their session or PAT, or the agent's own agent PAT);
  idempotent per run and kind; `409 run_has_no_session` for a run that never
  reached a conversation turn; Postgres app-state only. The outcome is merged
  into the run's `outcome` as `external_outcome` and audited as
  `agent.run_outcome.record` (never the note or URL).
- Session analysis: an external outcome is a new reconciliation rung,
  `external_outcome`, right after a person's own thumbs-up/down and before a
  recorded error, abrupt termination, long engagement and the model's
  verdict. The latest outcome wins (merged, then reverted, is a failure). The
  late-feedback sweep applies it with no LLM call.
- Docs: a retrospective-loop recipe (`docs/agent-recipes/retrospective-loop.md`)
  — a daily schedule that reports settled outcomes and proposes memories for
  human approval, and a weekly failure summary.

### Changed

- `agnes agent run` is now a group: `agnes agent run show <slug> <run_id>`
  and `agnes agent run outcome …`. The bare `agnes agent run <slug> <run_id>`
  still shows the run.
- The admin feedback queue (`GET /api/admin/telemetry/feedback`) and the
  conversation-corpus export's `feedback_json` entries now carry each row's
  `source` (`user` or `external_outcome`), so an external outcome is labelled
  rather than mistaken for a person's thumb.

### Internal

- `chat_message_feedback` gains `source` (`'user'` default,
  `'external_outcome'`, CHECK-constrained) and `external_ref` (migration
  0152, Postgres-only).
