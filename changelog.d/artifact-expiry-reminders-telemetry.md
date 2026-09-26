### Added
- Admins can configure workspace usage telemetry for Artifacts
  (`/admin/server-config` → artifacts section): an OTLP/HTTP logs endpoint,
  scope (`all`/`live`/`static`), identity inclusion and the live-event
  toggle, plus a write-only vault secret for the collector's auth headers
  (`agnes admin artifacts telemetry-headers set|clear|status`), a "Send
  test" action (`agnes admin artifacts telemetry-test`) and a delivery-health
  status view (`agnes admin artifacts telemetry-status`) showing backlog,
  last success/error and whether delivery is paused. Sending the actual
  usage records lands in follow-up work.

### Internal
- Added the schema for artifact expiry reminders and workspace usage
  telemetry: `artifacts` gained expiry-reminder settings
  (`expiry_reminder_days`, `expiry_remind_editors`, `expiry_reminder_agent_id`,
  `expiry_revision`), plus three new outbox/state tables,
  `artifact_expiry_notices`, `artifact_usage_events` and
  `artifact_usage_telemetry_state`
  (migrations `0168_artifact_expiry_telemetry` and
  `0169_usage_telemetry_state`). No reminder delivery yet — the reminder
  worker and telemetry emit/flush pipeline land in follow-up work.
