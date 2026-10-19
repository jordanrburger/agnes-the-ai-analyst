### Added
- **Agnes can report how it is used, to a receiver the operator chooses.** With the `product_events` switch on
  (off by default, Postgres app-state backends only), every action of a person or an agent writes one
  metadata-only row to the new `product_events` table: what happened, when, through which client, how long it
  took and whether it worked. Person ids are hashed, and no prompt, message, title, comment, query or file name
  is ever recorded. Set an HTTPS `endpoint` and the other settings in the `product_events` section of
  `/admin/server-config` and the worker sends the rows as JSON batches; with the switch off nothing is recorded
  and nothing leaves the instance. `include_person: false` leaves person ids and e-mail domains out of every
  batch and export.
- **`agnes admin product-events status|send-test|export|backfill|auth-header|endpoint-secret`**, backed by
  `/api/admin/product-events/*`, show delivery health, post one synthetic test event to the receiver, export
  the recorded events as NDJSON or CSV, and set the receiver's header line and secret path segment as
  write-only vault rows.
- **The local MCP bridge reports the tool calls it served itself.** `POST /api/me/product-events` takes the tool
  name, duration, outcome and the client's name and version; these reports are counted as usage and marked as
  client-reported.
- **A backfill rebuilds events from history before reporting was turned on.**
  `agnes admin product-events backfill --since <date>` re-derives them from users, chats, artifacts, agent
  runs, coding-agent sessions and MCP tool-call audits; a re-run adds nothing, and a session extended by a
  later upload updates its event in place.
- **One definition of an active person.** A person is active in an ISO week when they got a chat answer,
  created or edited an artifact, had an agent run they started finish without error, had a coding-agent session
  with at least one turn, or called an MCP tool the server saw itself. A schedule, a service account, an agent
  acting on its own and a call the bridge reported about itself never count.
- **New user page: Usage reporting.** It says what is recorded, what never leaves the instance and where an
  admin sees the status, and is listed only while the `product_events` switch is on.

### Changed
- **The MCP tool-call audit now says which client connected.** `mcp.tool_call` rows carry `params.client`, the
  name the MCP client declares at `initialize`, with the HTTP User-Agent as the fallback.
- **An MCP tool that returns an error payload is audited as a failed call**, where it used to be recorded as a
  success because it did not raise.
- **A first SSO sign-in writes `user.create`** to the audit log, and deactivating or reactivating a user writes
  `user.deactivate` or `user.activate` instead of `user.update`.
- **Applying an agent-builder proposal is audited** as `agent.builder.proposal_decided`.
- **A failed artifact data refresh is recorded**, with its duration and the error class.

### Internal
- `CLIENT_KINDS` gains `teams`, `api` and `webhook`.
- The header-validation and JSON-posting helpers of the artifact usage telemetry moved to
  `src/product_events/sink.py`; the old names in `src/artifacts/usage_telemetry.py` keep working.
- `scripts/verify_syncmap.py` refuses a `record(attrs=...)` call whose literal keys are outside `ATTR_KEYS`.
