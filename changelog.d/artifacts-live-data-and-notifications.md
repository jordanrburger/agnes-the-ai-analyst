### Added
- **Artifacts live data.** A version may carry a `queries.json` bundle of
  read-only SQL that runs against the catalog and renders inside the document
  through a small injected helper (`Agnes.data`/`refresh`/`freshness`/
  `onData`/`live`), authenticated by a short-lived, response-scoped data token
  rather than a credential of the artifact's own. *Same data for everyone*
  (`shared`) runs every query as an admin-managed service account and stores
  one snapshot; *Each reader sees their own* (`viewer`) runs each query as the
  reader and caches it for that reader alone. Only the head version's queries
  are served; freshness stays honest after a failure; results are bounded by
  per-query timeouts (also on BigQuery and Databricks remote statements),
  `max_result_bytes` and a per-artifact daily refresh cap; an optional public
  snapshot serves a `shared`, passwordless public artifact to anonymous
  readers. `agnes artifact data|data-settings`, MCP `artifact_data`/
  `artifact_refresh`/`artifact_data_settings`, and a built-in
  `artifact-live-data` skill. See `docs/artifacts.md` → *Live data*.
- **Service-account artifact audience.** A service account backing `shared`
  data carries the groups it may serve (`GET`/`PUT
  /api/admin/service-accounts/{id}/artifact-audience`, `agnes admin artifacts
  audience`, MCP `admin_artifacts_audience`). Sharing an artifact beyond that
  audience — an instance-wide or public artifact counts as `Everyone` — is
  refused `409 audience_exceeded`, and every change of reach is checked one at
  a time per artifact.
- **Readership.** An Editor may opt an artifact into recording reads — at
  most one per reader per 15-minute window, disclosed to readers — summarized
  in the *Access analytics* panel and at `GET /api/artifacts/{id}/reads`
  (`agnes artifact reads`, MCP `artifact_reads`).
- **Webhooks.** Up to five per artifact for its Editors, firing on
  `version`, `comment` and `read`, HMAC-SHA256-signed (`x-agnes-signature:
  sha256=…`, keyed with the secret shown once) through the SSRF-hardened
  agent-webhook transport; the body says what happened and when, never
  content or reader identity. *Send test* works on a saved webhook or a URL
  you have only typed, and the creation dialog explains how to verify a
  delivery with Python, Node.js and shell snippets. `agnes artifact webhook
  add|list|remove|test|test-url`, MCP `artifact_webhook_*`.
- **Watches.** Anyone who can read an artifact can follow its new versions and
  comments. A reader sets up a watch channel once — one of their own agents
  with a standing instruction, or a URL — and routes any number of artifacts
  into it; changes within the channel's window (immediately, every 15
  minutes, hourly or daily) arrive together as one agent run or one signed
  `artifacts.changed` POST. The agent runs as the reader, never as the owner,
  within its own scope and token budget, and answers in Agnes, Telegram or
  Slack. Access is re-checked before each delivery, a channel pauses after 5
  failed deliveries in a row, an agent channel reports when chat is off on
  the instance, and the owner never sees who watches. A **Watch** toggle on
  every list row (the first choice becomes your default channel), a
  *Watching* filter, a *Watch this artifact* section on someone else's
  artifact, a **My watches** page (`/me/artifact-watches`, also in the user
  menu), REST (`/api/me/artifact-watch-channels`, `/api/artifacts/{id}/watches`,
  `/api/me/artifact-watches`), `agnes artifact channel|watch …` and the
  `artifact_watch_channel_*` / `artifact_watch_*` MCP tools. Agent channels
  need agent profiles turned on. See `docs/artifacts.md` → *Watches*.
