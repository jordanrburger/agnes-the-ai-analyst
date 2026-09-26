### Added
- Artifacts: an owner (or Editor) can set an expiry-reminder lead time on a
  final artifact — days before `expires_at` (0 to turn reminders off, or the
  instance default) and whether Editors are also reminded; the human owner (or
  an admin; never an agent or other restricted principal) can also choose an
  agent to receive the digest, which runs as the owner — from the detail page's Lifecycle panel, `agnes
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
  `artifact_webhook_add`; never subscribed by default, a webhook created
  without `events` gets read/version/comment), and the chosen agent gets one
  run as the owner.
  Each reminder goes out once per expiry; changing the expiry drops a
  pending one, including an expiry webhook delivery already queued.
- Admins can configure workspace usage telemetry for Artifacts
  (`/admin/server-config` → artifacts section): an OTLP/HTTP logs endpoint,
  scope (`all`/`live`/`static`), identity inclusion and the live-event
  toggle, plus a write-only vault secret for the collector's auth headers
  (`agnes admin artifacts telemetry-headers set|clear|status`), a "Send
  test" action (`agnes admin artifacts telemetry-test`) and a delivery-health
  status view (`agnes admin artifacts telemetry-status`) showing backlog,
  last success/error, whether delivery is paused and how many records the
  collector has rejected.
- Artifacts workspace usage telemetry is sent. While enabled, opens (deduped
  per person per 15 minutes; never an admin's view-as open), version
  publishes/head changes/deletes, comments, sharing changes that changed
  something, status/expiry changes and expiry reminders, and
  completed live-data refreshes each queue one `agnes.artifact.*` OTLP log
  record, and a daily `agnes.artifact.usage.daily` summary per active
  artifact goes out at 00:15 UTC (once per artifact, day and the data mode
  the activity happened under, with agent opens counted apart from
  anonymous ones). Records carry counts and ids only — never
  content, comment text, query data or links; with identity on, the
  signed-in person's id/email/name (never for anonymous readers or agents),
  removed again at send time from queued records once identity is turned
  off. Delivery retries with backoff for 24 hours (older events are dropped,
  never sent late), pauses after five failed sends in a row (retrying one
  batch an hour, and resumed at once by saving the config or a passing
  test), and the local outbox keeps events 30 days (pruned daily even
  while telemetry is off). Turning the live event stream off also stops
  records already queued (the daily summary still counts them). Records a collector rejects through an OTLP
  partial success are not retried (per the OTLP spec); they are counted and
  the collector's reason is shown as the last error.
- Artifacts: an expiry that is not at midnight UTC now shows with its time
  ("10 October 2026, 15:00 UTC") in the status bar, the reader menu and
  expiry reminders; a midnight-UTC expiry still reads as the last valid day.

### Internal
- Added the schema for artifact expiry reminders and workspace usage
  telemetry: `artifacts` gained expiry-reminder settings
  (`expiry_reminder_days`, `expiry_remind_editors`, `expiry_reminder_agent_id`,
  `expiry_revision`), plus three new outbox/state tables,
  `artifact_expiry_notices`, `artifact_usage_events` and
  `artifact_usage_telemetry_state`
  (migrations `0168_artifact_expiry_telemetry` and
  `0169_usage_telemetry_state`).
- The Artifacts E2E stack gained an `otlp-sink` receiver and an end-to-end
  test for expiry reminders and workspace usage telemetry
  (`tests/e2e/artifacts/test_reminders_telemetry_e2e.py`, opt-in with
  `AGNES_E2E_ARTIFACTS=1`). The sink is reachable only through a test-only
  hook mounted into the E2E stack; the product's SSRF guard is unchanged.
