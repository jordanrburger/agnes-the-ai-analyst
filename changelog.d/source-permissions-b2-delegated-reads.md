### Added
- **A `passthrough` BigQuery table is now read under the asking person's own
  Google account**, so BigQuery's IAM, policy tags, data masking and row access
  policies apply per person and Agnes can only narrow them. Live reads that
  answered `409 passthrough_reads_unavailable` (`/api/query`, `agnes query`,
  MCP `query`, catalog samples, viewer-mode artifact live data,
  viewer-identity data apps) now run as the person. Postgres app-state only.
  See `docs/source-permissions.md`.
- **A chat session that reads data as its starter becomes private to them.**
  Before the first such read, one atomic update marks the session private;
  from then on only the starter can read, drive, share or join it: the agent's
  owner and agent PATs get `404 session_not_found` on `/api/v1/sessions/{id}`
  and its artifacts, invite, join and fork answer `403 session_private`, run
  history stores no summary of the answer and no structured outcome
  (`response_format`), and the conversation corpus export
  and session facets leave it out. A read in a session that cannot be private
  (shared or co-driven conversations, someone else's shared agent, Slack
  channel threads) is refused `403 session_not_private`; inviting someone into
  a conversation marks it `shared` first, so the two can never both happen.
  Delegation (`@delegate`) follows the rule both ways: a private session
  delegates only to the starter's own agent (otherwise the result is
  `denied`, `session_private`) and its child is created private; a delegated
  child reads as the person only when its parent is private to the same
  starter, and the answer goes back only while that holds. An admin viewing
  as the starter gets `404` on the private session's transcript, files and
  `/api/v1/sessions/{id}` routes, and `GET /api/chat/sessions` leaves the
  private session out of the list.
  A web co-drive participant's turn marks the session `foreign_driver`, as the
  API drive path does; marking a session that became private meanwhile is
  refused (`403 session_private`, the WebSocket closes `4403
  session_private`), so a drive racing the first read never runs in it. Audit action `source_access.session_private`. Agent
  memory notebooks and artifacts an agent publishes from the rows can still
  carry them to others and are not refused in this release.
- **View-as never reads as the viewed-as person.** The view-as actor travels
  with the request to the check on the main host and the artifact reader host
  alike: a viewer-mode refresh and cached viewer rows of an artifact that
  reads passthrough BigQuery are refused `principal_unresolvable` under
  view-as, and no data-app viewer token is minted under view-as while any
  BigQuery table reads as passthrough. A viewer-identity data app reads
  passthrough tables with the viewer's own login through Agnes; its code
  receives exactly the rows the viewer may read, never the credential.
- **Signing in another way connects BigQuery in the next step.** After a
  browser sign-in through single sign-on (including Okta), Microsoft,
  Keboola, an email link or a password, a person without an active BigQuery
  credential is sent to Google's consent screen while any BigQuery table
  reads as passthrough, and then on to where they were going. Declining lands
  there too; sign-in never fails because of it and the step is offered once.
  `GET /api/source-credentials/{connection}/connect` takes an optional `next`.
- **People connect their own Google account** on My connections, with
  `agnes sources connect|status|disconnect bigquery`, or by following the
  `connect_url` a refusal carries. MCP `source_credentials_status` reports the
  state. The catalog's Preview data dialog shows that link as Connect, on
  the React page as on the legacy one. `GET /api/me/connections` carries the
  card as `source_credentials` and maps its connect banner. The REST routes are
  `/api/source-credentials`. The flow reuses the
  instance's Google sign-in client. Operators add
  `https://<your-host>/api/source-credentials/callback` as a redirect URI and
  grant each person `roles/bigquery.jobUser` on the billing project (see
  `docs/DEPLOYMENT.md`).
- **Signing in with Google connects BigQuery in the same step** while any
  BigQuery connection or table is `passthrough`. The sign-in consent also asks
  for `cloud-platform.read-only` with offline access, and the credential is
  stored when the person grants it and their verified Google email matches
  their account. Unticking the scope, a missing refresh token or a mismatch
  leaves sign-in working and the person unconnected; an unticked scope is
  audited `connect_refused` (`scope_not_granted`), and the connect flow
  refuses it the same way with a banner asking to connect again and tick the
  BigQuery box. While the modes cannot be worked out, sign-in asks for the
  sign-in scopes only. If Google refuses the
  sign-in because of the data scope, Agnes retries it once without the scope.
  Operators add the data scope to the sign-in client's consent screen.
- **Passthrough reads run as BigQuery `jobs.query`, capped by
  `maximumBytesBilled`** (the existing `bq_max_scan_bytes` cap). A query over
  the cap answers `remote_scan_too_large`. A query over row-level-security
  tables, whose bytes BigQuery does not report, is recorded with
  `bytes_scanned: null`. Every job is bounded by
  `data_source.bigquery.query_timeout_ms`. Catalog samples run as the person,
  are billed, and are never cached.
- **What a read as the person cannot do is a structured refusal, never a read
  as the service account.** New reasons: `credential_missing`,
  `credential_expired`, `principal_unresolvable`,
  `cross_source_passthrough_unsupported` (400), `protected_in_source` (naming
  the table and the policy-tagged columns, so `SELECT * EXCEPT (…)` recovers)
  and `source_unavailable` (502). Owner-identity data apps and agent PATs are
  refused `principal_unresolvable`. Audit actions: `source_access.connect`,
  `connect_refused`, `disconnect`, `token_refresh_failed` and
  `credential_rejected`.
- **A query that outlives its access token keeps running.** A token is handed
  out only with the read deadline plus 60 seconds of life left, and one that
  lapses mid-query is renewed in place while BigQuery keeps polling the same
  job; a renewed token has at least 5 minutes of life left, and a renewal for
  a read that started before a reconnect never takes the new connection's
  token. A 401 from BigQuery never expires the credential: only Google refusing
  a refresh (`invalid_grant`) does. A 401 that survives the renewal audits
  `source_access.credential_rejected`, makes the next request refresh (unless
  another replica already stored a newer token), and
  answers `source_unavailable`. Requests waiting on another replica's refresh
  wait up to 15 seconds with backoff (was about 2), and the refresh lease
  lives the token-endpoint timeout plus 10 seconds, renewed while it runs
  (was 90 seconds, not renewed).
- **Chat sessions record which credential started them** (their session
  origin). Inside a session started by an agent API key, an agent webhook
  trigger or an artifact watch, a routed Slack thread, or a session driven by
  someone other than the person who started it, passthrough reads are
  refused `principal_unresolvable` with a hint naming the cause. The origins
  that read as the person are a fixed list (web chat, user PAT, schedule,
  Slack direct message); anything else, including a Slack channel thread a
  person started, a Teams or other API session and an origin a job payload
  carried that is not on the list, is refused. Forked co-sessions and their
  private copies inherit the origin of the conversation they came from.

### Changed
- **Connecting BigQuery is refused where nothing reads as the person.**
  `GET /api/source-credentials/bigquery/connect` lands on My connections with
  `passthrough_not_enabled` when no BigQuery table reads as passthrough (and
  `enforcement_unresolvable` while the modes cannot be read) instead of parking
  an unused refresh token. Its limit of six starts a minute per person now
  counts through the coordination backend, across replicas.
- **The Google account must match the Agnes email without Unicode case
  folding.** Domains compare exactly (non-ASCII ones in IDNA form) and the
  part before `@` ignores letter case only when it is ASCII, so lookalike
  characters such as the Kelvin sign or a dotless `ı` no longer match.
- **Sessions from before this release now count as unknown in passthrough.**
  Agent-API and other API sessions, Teams sessions and Slack threads created
  before this release are treated as unknown and refused passthrough reads.
  Older web chats and Slack direct messages read as their owner.

### Internal
- The Google identity token the BigQuery connect callback receives is
  verified with authlib (RS256 against the keys named by Google's OpenID
  metadata, cached five minutes and refetched once on an unknown key id,
  10-second fetch timeout; issuer, audience, expiry and issue time checked)
  instead of the google-auth SDK.
- New Alembic revision `0203_chat_session_private_since`:
  `chat_sessions.private_since`, set once by the claim that makes a session
  private before its first delegated read; a concurrent first claim audits
  once.
- New Alembic revision `0204_chat_session_delegated_from`:
  `chat_sessions.delegated_from` records the session a delegate child was
  spawned from, so the claim can require that parent to be private to the
  same starter. The TLA+ model `SessionFlow.tla` pins the private-session
  rule, delegation included (`SessionFlow__delegation.cfg` shows the leak
  before the fix).
- New Alembic revision `0202_source_cred_generation_seq`: the credential
  generation comes from the sequence `source_user_credentials_generation_seq`
  (existing rows renumbered from it), so a disconnect and reconnect never
  reuse a generation and a stale refresh, rejection or cooldown cannot reach
  the new credential.
- The credential and OAuth-flow tables and the chat
  session `origin` column this release starts using were created by
  `0184_source_user_credentials` and `0185_chat_session_origin` (with
  `0186_merge_source_access`, `0188_merge_agent_wallet` and
  `0200_merge_source_access_core`). The `source_user_credentials` and
  `source_oauth_flows` repositories are Postgres-only. The TLA+ model of the
  data-access gateway lives in `formal/source_permissions/`.
