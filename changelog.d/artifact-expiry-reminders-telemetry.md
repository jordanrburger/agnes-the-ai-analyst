### Internal
- Added the schema for artifact expiry reminders and workspace usage
  telemetry: `artifacts` gained expiry-reminder settings
  (`expiry_reminder_days`, `expiry_remind_editors`, `expiry_reminder_agent_id`,
  `expiry_revision`), plus two new outbox tables,
  `artifact_expiry_notices` and `artifact_usage_events`
  (migration `0168_artifact_expiry_telemetry`). No user-facing behavior yet —
  the reminder worker and telemetry emitters land in follow-up work.
