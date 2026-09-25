### Changed

- **A later success clears earlier failures.** When a scheduled run
  succeeds, that schedule's earlier failures, unanswered questions and
  flagged runs stop asking for you: they leave the rail badge, the row's dot
  and the "earlier needs you" note. They stay in the run history, marked
  "Cleared by a later run", and keep their status. This replaces the earlier
  rule that a failure a later success had covered kept asking until
  dismissed. Runs gain a `cleared_by` field (`person`, `later_success` or
  `null`).

### Added

- **Dismiss many at once.** `POST /api/v1/agent-runs/attention/acknowledge`
  dismisses every run waiting on you, or one schedule's, in one request, and
  answers with the badge's new number. A Schedules row's Dismiss now uses
  it, so it can no longer half-succeed. CLI:
  `agnes agent runs --attention --dismiss [--schedule <name>]`. MCP:
  `agent_attention_dismiss`.
