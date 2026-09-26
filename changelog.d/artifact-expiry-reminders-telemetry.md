### Added
- Artifacts: an owner (or Editor) can set an expiry-reminder lead time on a
  final artifact — days before `expires_at` (0 to turn reminders off, or the
  instance default), whether Editors are also reminded, and an agent to
  receive the digest — from the detail page's Lifecycle panel, `agnes
  artifact settings --remind-days/--remind-editors/--remind-agent`, or the
  `artifact_settings` MCP tool. An admin can set the instance-wide default
  lead time and enforce it for every artifact in `/admin/server-config`
  (`artifacts.expiry_reminders.*`).
- Artifacts: expiry reminders are sent. Every 15 minutes a final artifact
  nearing (or past) its `expires_at` reminds its owner — and, when asked, its
  Editors — by email and Telegram/Slack, with a "Review expiry" link; URL
  webhooks can subscribe to the new `expiry` event (`kinds:
  ["expiry.expiring"|"expiry.expired"]`, the detail page's "Expiry"
  checkbox, `agnes artifact webhook add --events …,expiry`, MCP
  `artifact_webhook_add`), and the chosen agent gets one run as the owner.
  Each reminder goes out once per expiry; changing the expiry drops a
  pending one.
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
  `0169_usage_telemetry_state`).
